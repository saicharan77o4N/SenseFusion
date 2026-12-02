"""Causal streaming acquisition of simulated Cartesian GPS-like positions."""

import csv
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Optional

from .simulate_gps import COLUMNS


@dataclass(frozen=True)
class GpsReading:
    measurement_id: str
    timestamp_ns: int
    relative_timestamp_ns: int
    position_m: tuple
    horizontal_std_m: float
    vertical_std_m: float
    coordinate_frame: str
    provenance: str
    sampling_hz: float
    seed: int


@dataclass(frozen=True)
class GpsSelection:
    reading: Optional[GpsReading]
    age_ns: Optional[int]
    state: str
    is_new: bool


class GpsSensor:
    """Read chronological CSV with one-row lookahead, validating incrementally."""

    def __init__(self, path, origin_ns, *, max_age_ns=None):
        if not isinstance(origin_ns, int) or isinstance(origin_ns, bool) or origin_ns < 0 or (max_age_ns is not None and (not isinstance(max_age_ns, int) or isinstance(max_age_ns, bool) or max_age_ns < 0)):
            raise ValueError("Origin and maximum age must be non-negative integer nanoseconds")
        self.origin_ns, self.max_age_ns = origin_ns, max_age_ns
        self.path = Path(path).resolve()
        self._file = self.path.open(newline="", encoding="utf-8-sig")
        self._closed = False
        self._last_stamp = self._last_query = self._current = None
        self._frame = None
        try:
            self._reader = csv.DictReader(self._file, strict=True)
            fields = self._reader.fieldnames
            if not fields or len(set(fields)) != len(fields) or not set(COLUMNS).issubset(fields):
                raise ValueError("Missing or duplicate GPS columns")
            self._next = self._read_row()
            if self._next is None:
                raise ValueError("GPS dataset is empty")
        except BaseException:
            self.close()
            raise

    def _read_row(self):
        try:
            row = next(self._reader, None)
            if row is None:
                return None
            if None in row or any(v is None for v in row.values()):
                raise ValueError("Incorrect field count")
            stamp, origin, seed = int(row["timestamp_ns"]), int(row["origin_ns"]), int(row["seed"])
            position = tuple(float(row[k]) for k in ("x_m", "y_m", "z_m"))
            horizontal, vertical, rate = (float(row[k]) for k in ("horizontal_std_m", "vertical_std_m", "sampling_hz"))
            frame, provenance = row["coordinate_frame"].strip(), row["provenance"].strip()
            if stamp < 0 or origin != self.origin_ns or seed < 0 or not all(math.isfinite(x) for x in (*position, horizontal, vertical, rate)) or horizontal < 0 or vertical < 0 or rate <= 0 or not frame or not provenance:
                raise ValueError("Invalid GPS data, provenance, or time origin")
            if self._last_stamp is not None and stamp <= self._last_stamp:
                raise ValueError("GPS timestamps must increase strictly")
            if self._frame is not None and frame != self._frame:
                raise ValueError("GPS coordinate frame changed")
            self._last_stamp, self._frame = stamp, frame
            return GpsReading(f"{self.path}|{stamp}", stamp, stamp - origin, position, horizontal, vertical, frame, provenance, rate, seed)
        except (ValueError, TypeError, csv.Error) as exc:
            raise ValueError(f"Invalid GPS reading near line {self._reader.line_num}: {exc}") from exc

    def read_at(self, timestamp_ns):
        if self._closed:
            raise ValueError("GPS sensor is closed")
        if not isinstance(timestamp_ns, int) or isinstance(timestamp_ns, bool) or (self._last_query is not None and timestamp_ns < self._last_query):
            raise ValueError("GPS queries must be nondecreasing integer nanoseconds")
        self._last_query = timestamp_ns
        old = self._current
        try:
            while self._next is not None and self._next.timestamp_ns <= timestamp_ns:
                self._current = self._next
                self._next = self._read_row()
        except Exception:
            self.close()
            raise
        if self._current is None:
            return GpsSelection(None, None, "unavailable", False)
        age = timestamp_ns - self._current.timestamp_ns
        new = old is not self._current
        return GpsSelection(self._current, age, "stale" if self.max_age_ns is not None and age > self.max_age_ns else ("new" if new else "previous"), new)

    def close(self):
        if not self._closed:
            self._closed = True
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
