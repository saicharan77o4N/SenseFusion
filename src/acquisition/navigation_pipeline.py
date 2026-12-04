"""Independent Newer College LiDAR and IMU replay; no reference poses used."""

from dataclasses import dataclass
import math
import time
from typing import Optional, Tuple

from .imu_sensor import ImuReading, ImuSensor
from .lidar_sensor import LidarScan, LidarSensor
from .gps_sensor import GpsSelection, GpsSensor


@dataclass(frozen=True)
class NavigationObservation:
    lidar: LidarScan
    imu_readings: Tuple[ImuReading, ...]
    previous_scan_timestamp_ns: Optional[int]
    timestamp_ns: int
    relative_timestamp_ns: int
    imu_availability: str
    provenance: dict
    gps: Optional[GpsSelection] = None


class NavigationPipeline:
    """Replay LiDAR and causal IMU intervals without applying calibration.

    The first observation is explicitly initialization: its IMU batch is empty,
    and earlier IMU samples are discarded. Thereafter intervals are (prev, now].
    This independent recording is not synchronized with the fire mission.
    """

    def __init__(self, manifest_path, imu_path, *, playback_speed=1.0, real_time=False, gps_path=None, gps_max_age_ns=None, project_root=None):
        if not math.isfinite(playback_speed) or playback_speed <= 0:
            raise ValueError("Playback speed must be finite and positive")
        self.lidar = None
        self.imu = None
        self.gps = None
        self._closed = False
        self._close_error = None
        self._previous = None
        self._wall_start = None
        self.playback_speed = playback_speed
        self.real_time = real_time
        try:
            self.lidar = LidarSensor(manifest_path) if project_root is None else LidarSensor(manifest_path, project_root=project_root)
            self.imu = ImuSensor(imu_path, self.lidar.origin_ns)
            if gps_path is not None:
                self.gps = GpsSensor(gps_path, self.lidar.origin_ns, max_age_ns=gps_max_age_ns)
            self.calibration = self.lidar.calibration
            self.provenance = {**self.lidar.provenance, "imu_path": str(imu_path),
                               "synchronization": "Independent navigation recording; not synchronized with the fire mission"}
        except BaseException as primary:
            self._close_after_failure(primary)
            raise

    def read(self) -> Optional[NavigationObservation]:
        if self._closed:
            return None
        try:
            scan = self.lidar.read()
            if scan is None:
                self.close()
                return None
            previous = self._previous
            if previous is None:
                # Consume anything up to the first scan without assigning an
                # unknown pre-scan interval to the initial observation.
                self.imu.read_interval(scan.timestamp_ns, scan.timestamp_ns)
                readings = ()
                state = "initializing"
            else:
                readings = tuple(self.imu.read_interval(previous, scan.timestamp_ns))
                state = "available" if readings else "empty_interval"
            if self.real_time:
                if self._wall_start is None:
                    self._wall_start = time.monotonic()
                delay = self._wall_start + scan.relative_timestamp_ns / 1e9 / self.playback_speed - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            gps = self.gps.read_at(scan.timestamp_ns) if self.gps is not None else None
            self._previous = scan.timestamp_ns
            return NavigationObservation(scan, readings, previous, scan.timestamp_ns,
                                         scan.relative_timestamp_ns, state, self.provenance, gps)
        except BaseException as primary:
            self._close_after_failure(primary)
            raise

    def _close_after_failure(self, primary):
        try:
            self.close()
        except (Exception, KeyboardInterrupt) as cleanup:
            if isinstance(cleanup, KeyboardInterrupt) and not isinstance(primary, KeyboardInterrupt):
                raise
            if cleanup is not primary:
                primary.add_note(f"Navigation cleanup also failed: {cleanup}")

    def close(self):
        if self._closed:
            if self._close_error is not None:
                raise self._close_error
            return
        self._closed = True
        errors = []
        for reader in (self.gps, self.imu, self.lidar):
            if reader is not None:
                try:
                    reader.close()
                except (Exception, KeyboardInterrupt) as exc:
                    errors.append(exc)
        if errors:
            self._close_error = next((exc for exc in errors if isinstance(exc, KeyboardInterrupt)), errors[0])
            for exc in errors:
                if exc is not self._close_error:
                    self._close_error.add_note(f"Additional navigation cleanup failure: {type(exc).__name__}: {exc}")
            raise self._close_error

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
