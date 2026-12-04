"""Combine existing environmental observations with causal audio windows."""

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Union

from .audio_sensor import AudioSensor, AudioWindow
from .environment_pipeline import EnvironmentPipeline, EnvironmentalObservation


@dataclass(frozen=True)
class MissionObservation:
    environment: EnvironmentalObservation
    audio: Optional[AudioWindow]
    audio_age_seconds: Optional[float]
    audio_state: str
    audio_is_new: bool


class MissionPipeline:
    """Own an environmental pipeline and an independent audio stream.

    Audio time is mapped to the video playback timeline using the supplied
    offset. No event-annotation or ground-truth file is opened.
    """

    def __init__(self, environment_pipeline: EnvironmentPipeline, audio_path: Union[str, Path], *,
                 sensor_id: str = "audio", window_duration: float = 1.0, hop_duration: float = 0.5,
                 timeline_offset: float = 0.0, provenance: Optional[Mapping[str, str]] = None,
                 max_age: Optional[float] = None) -> None:
        self.environment_pipeline = environment_pipeline
        self._closed = False
        self._close_error = None
        self.audio_sensor = None
        try:
            self.audio_sensor = AudioSensor(audio_path, sensor_id, window_duration=window_duration,
                                            hop_duration=hop_duration, timeline_offset=timeline_offset,
                                            provenance=provenance, max_age=max_age)
        except BaseException:
            self.close()
            raise

    def read(self) -> Optional[MissionObservation]:
        """Return the next environmental observation with the latest audio."""
        if self._closed:
            return None
        try:
            environment = self.environment_pipeline.read()
            if environment is None:
                self.close()
                return None
            audio = self.audio_sensor.read_at(environment.video.timestamp_seconds)
            return MissionObservation(environment, audio.window, audio.age_seconds, audio.state, audio.is_new)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Close both owned pipelines, including after errors."""
        if self._closed:
            if self._close_error is not None:
                raise self._close_error
            return
        self._closed = True
        try:
            try:
                if self.audio_sensor is not None:
                    self.audio_sensor.close()
            finally:
                self.environment_pipeline.close()
        except (Exception, KeyboardInterrupt) as exc:
            self._close_error = exc
            raise

    def __enter__(self) -> "MissionPipeline":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
