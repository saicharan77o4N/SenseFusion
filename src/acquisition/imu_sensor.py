"""Sequential Ouster IMU CSV reading with exact integer timestamps."""

import csv
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Optional, Tuple


@dataclass(frozen=True)
class ImuReading:
    timestamp_ns: int
    relative_timestamp_ns: int
    angular_velocity_rad_s: Tuple[float, float, float]
    acceleration_m_s2: Tuple[float, float, float]
    sensor_id: str = "ouster_imu"


class ImuSensor:
    """Read strict chronological IMU samples with one-row lookahead."""

    COLUMNS = ("sec", "nsec", "wx [rad s^-1]", "wy [rad s^-1]", "wz [rad s^-1]", "ax [m s^-2]", "ay [m s^-2]", "az [m s^-2]")

    def __init__(self, path, origin_ns: int):
        if not isinstance(origin_ns, int) or isinstance(origin_ns, bool):
            raise ValueError("Origin must be integer nanoseconds")
        self.origin_ns = origin_ns
        self._file = Path(path).open(newline="", encoding="utf-8-sig")
        self._closed = False
        self._last_row = None
        self._last_end = None
        try:
            self._reader = csv.DictReader(self._file, strict=True)
            headers = self._reader.fieldnames
            if not headers or len(set(headers)) != len(headers) or not set(self.COLUMNS).issubset(headers):
                raise ValueError("IMU CSV missing required columns or has duplicate headers")
            self._next = self._read_row()
            if self._next is None:
                raise ValueError("IMU CSV is empty")
        except BaseException:
            self.close()
            raise

    def _read_row(self) -> Optional[ImuReading]:
        try:
            row = next(self._reader, None)
            if row is None:
                return None
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Incorrect IMU field count")
            seconds, nanos = int(row["sec"]), int(row["nsec"])
            if seconds < 0 or not 0 <= nanos < 1_000_000_000:
                raise ValueError("Invalid IMU timestamp")
            stamp = seconds * 1_000_000_000 + nanos
            if self._last_row is not None and stamp <= self._last_row:
                raise ValueError("IMU timestamps must increase strictly")
            values = tuple(float(row[key]) for key in self.COLUMNS[2:])
            if not all(math.isfinite(value) for value in values):
                raise ValueError("IMU values must be finite")
            self._last_row = stamp
            return ImuReading(stamp, stamp - self.origin_ns, values[:3], values[3:])
        except (ValueError, TypeError, csv.Error) as exc:
            raise ValueError(f"Invalid IMU row near line {self._reader.line_num}: {exc}") from exc

    def read_interval(self, start_ns: int, end_ns: int) -> list:
        """Consume and return readings in (start_ns, end_ns]. No rewinding."""
        if self._closed:
            raise ValueError("IMU sensor is closed")
        if any(isinstance(x, bool) or not isinstance(x, int) for x in (start_ns, end_ns)) or end_ns < start_ns:
            raise ValueError("Interval bounds must be ordered integer nanoseconds")
        if self._last_end is not None and start_ns < self._last_end:
            raise ValueError("IMU intervals cannot overlap or move backwards")
        readings = []
        try:
            while self._next is not None and self._next.timestamp_ns <= end_ns:
                current = self._next
                if current.timestamp_ns > start_ns:
                    readings.append(current)
                self._next = self._read_row()
        except Exception:
            self.close()
            raise
        self._last_end = end_ns
        return readings

    def close(self):
        if not self._closed:
            self._closed = True
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
