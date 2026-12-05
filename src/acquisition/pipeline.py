"""Coordinate pair-specific alignment and sequential video replay.

All alignment uses estimated playback timestamps; capture synchronization and
the absence of drift are not verified. Thermal offsets are added to its time.
"""

import hashlib
import json
import math
from pathlib import Path
from typing import Mapping, Optional, Union

from . import synchronization
from .replay_engine import MultimodalObservation, ReplayEngine
from .video_sensor import VideoSensor


class AcquisitionPipeline:
    """Own RGB and thermal sensors and provide timestamp-based observations.

    Modes are ``automatic``, ``manual`` and ``disabled``. The applied offset
    adjusts thermal playback timestamps relative to RGB. Automatic diagnostics
    are available in ``synchronization_result``; a false possible_drift flag
    is not proof that drift is absent.
    """

    def __init__(self, rgb_path: Union[str, Path], thermal_path: Union[str, Path], *,
                 synchronization_mode: str = "automatic", manual_offset: float = 0.0,
                 tolerance: float = 0.02, playback_speed: float = 1.0,
                 real_time: bool = False, synchronization_settings: Optional[Mapping] = None,
                 cache_dir: Union[str, Path] = "outputs/synchronization") -> None:
        if synchronization_mode not in ("automatic", "manual", "disabled"):
            raise ValueError("Synchronization mode must be automatic, manual or disabled")
        if not math.isfinite(manual_offset):
            raise ValueError("Manual offset must be finite")
        self.synchronization_mode = synchronization_mode
        self.synchronization_result = None
        self.cache_hit = False
        self.cache_path = None
        self.applied_offset = 0.0
        self.synchronization_status = "disabled"
        self._replay = None
        if synchronization_mode == "automatic":
            settings = {"sampling_rate": 10, "analysis_duration": 180, "window_duration": 20,
                        "max_offset": 5.0, "min_overlap": 3.0, "resize": [64, 48]}
            overrides = dict(synchronization_settings or {})
            if set(overrides) - set(settings):
                raise ValueError("Unknown synchronization setting")
            settings.update(overrides)
            settings["resize"] = list(settings["resize"])
            # Include source identity, settings and version in the cache key. The
            # existing loader independently checks the same information.
            identity = {"rgb": synchronization._identity(str(rgb_path)),
                        "thermal": synchronization._identity(str(thermal_path)),
                        "settings": settings, "version": synchronization.ALGORITHM_VERSION}
            key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
            self.cache_path = Path(cache_dir) / (key + ".json")
            if self.cache_path.exists():
                try:
                    self.synchronization_result = synchronization.load_result(
                        str(self.cache_path), str(rgb_path), str(thermal_path), settings)
                    self.cache_hit = True
                except (ValueError, KeyError, TypeError, OSError):
                    pass  # Recalculate an unreadable or incompatible cache.
            if self.synchronization_result is None:
                self.synchronization_result = synchronization.estimate_offset(
                    str(rgb_path), str(thermal_path), **settings)
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.synchronization_result.save(str(self.cache_path))
            result = self.synchronization_result
            if (result.reliable and not result.possible_drift and result.estimated_offset is not None
                    and math.isfinite(result.estimated_offset)):
                self.applied_offset = result.estimated_offset
                self.synchronization_status = "estimated"
            else:
                self.synchronization_status = "uncertain"
        elif synchronization_mode == "manual":
            self.applied_offset = manual_offset
            self.synchronization_status = "manual"

        sensors = []
        try:
            for sensor_id, path in (("rgb", rgb_path), ("thermal", thermal_path)):
                sensors.append(VideoSensor(path, sensor_id))
            durations = [getattr(sensor, "duration_seconds", None) for sensor in sensors]
            self.duration_seconds = (max(durations[0], durations[1] + self.applied_offset)
                                     if all(type(item) in (int, float) and math.isfinite(item) and item > 0
                                            for item in durations) else None)
            self._replay = ReplayEngine(sensors, offsets={"thermal": self.applied_offset},
                                        tolerance=tolerance, playback_speed=playback_speed,
                                        real_time=real_time)
        except BaseException:
            for sensor in sensors:
                sensor.close()
            raise

    def read(self) -> Optional[MultimodalObservation]:
        """Return the next observation, or None after replay ends or closes."""
        return self._replay.read() if self._replay is not None else None

    def close(self) -> None:
        """Release all video resources; safe to call repeatedly."""
        if self._replay is not None:
            self._replay.close()

    def __enter__(self) -> "AcquisitionPipeline":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
