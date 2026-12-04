"""Sequential, timestamp-based replay of video sensors."""

from dataclasses import dataclass
import math
import time
from typing import Dict, Iterable, Mapping, Optional

from .video_sensor import SensorFrame, VideoSensor


@dataclass
class MultimodalObservation:
    """Frames grouped around a common estimated playback timestamp."""

    timestamp_seconds: float
    frames: Dict[str, Optional[SensorFrame]]


class ReplayEngine:
    """Group the earliest pending frame with frames within the tolerance.

    Offsets are added to sensor playback timestamps and default to zero.
    Actual capture synchronization is unverified. Each frame is used once.
    The engine owns the supplied sensors and closes them on close or exhaustion.
    """

    def __init__(self, sensors: Iterable[VideoSensor],
                 offsets: Optional[Mapping[str, float]] = None,
                 tolerance: float = 0.02, playback_speed: float = 1.0,
                 real_time: bool = False) -> None:
        self._sensors = list(sensors)
        ids = [sensor.sensor_id for sensor in self._sensors]
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("Provide at least one sensor with unique IDs")
        self.offsets = dict(offsets or {})
        if set(self.offsets) - set(ids):
            raise ValueError("Offsets contain an unknown sensor ID")
        if any(not math.isfinite(value) for value in self.offsets.values()):
            raise ValueError("Offsets must be finite")
        if not math.isfinite(tolerance) or tolerance < 0:
            raise ValueError("Tolerance must be finite and non-negative")
        if not math.isfinite(playback_speed) or playback_speed <= 0:
            raise ValueError("Playback speed must be finite and positive")
        self.tolerance = tolerance
        self.playback_speed = playback_speed
        self.real_time = real_time
        self._pending: Dict[str, Optional[SensorFrame]] = {}
        self._started = False
        self._closed = False
        self._close_error = None
        self._wall_start = 0.0
        self._playback_start = 0.0

    def _timestamp(self, frame: SensorFrame) -> float:
        return frame.timestamp_seconds + self.offsets.get(frame.sensor_id, 0.0)

    def read(self) -> Optional[MultimodalObservation]:
        """Return the next observation, or None after all streams end."""
        if self._closed:
            return None
        try:
            if not self._started:
                for sensor in self._sensors:
                    self._pending[sensor.sensor_id] = sensor.read()
                self._started = True
            available = [frame for frame in self._pending.values() if frame is not None]
            if not available:
                self.close()
                return None
            timestamp = min(self._timestamp(frame) for frame in available)
            if self.real_time:
                if not hasattr(self, "_clock_started"):
                    self._wall_start = time.monotonic()
                    self._playback_start = timestamp
                    self._clock_started = True
                delay = self._wall_start + (timestamp - self._playback_start) / self.playback_speed - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            frames: Dict[str, Optional[SensorFrame]] = {}
            for sensor in self._sensors:
                frame = self._pending[sensor.sensor_id]
                if frame is not None and self._timestamp(frame) - timestamp <= self.tolerance:
                    frames[sensor.sensor_id] = frame
                    self._pending[sensor.sensor_id] = sensor.read()
                else:
                    frames[sensor.sensor_id] = None
            return MultimodalObservation(timestamp, frames)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        """Release all owned sensors; safe to call repeatedly."""
        if self._closed:
            if self._close_error is not None:
                raise self._close_error
            return
        self._closed = True
        errors = []
        for sensor in self._sensors:
            try:
                sensor.close()
            except (Exception, KeyboardInterrupt) as exc:
                errors.append(exc)
        self._pending.clear()
        if errors:
            self._close_error = next((exc for exc in errors if isinstance(exc, KeyboardInterrupt)), errors[0])
            for exc in errors:
                if exc is not self._close_error:
                    self._close_error.add_note(f"Additional video cleanup failure: {type(exc).__name__}: {exc}")
            raise self._close_error

    def __enter__(self) -> "ReplayEngine":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
