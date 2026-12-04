"""Attach causal environmental readings to existing video observations."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from .numeric_sensor import NumericSensor, SensorReading
from .pipeline import AcquisitionPipeline
from .replay_engine import MultimodalObservation


@dataclass(frozen=True)
class EnvironmentalObservation:
    video: MultimodalObservation
    gas: Optional[SensorReading]
    temperature: Optional[SensorReading]
    gas_age_seconds: Optional[float]
    temperature_age_seconds: Optional[float]
    gas_state: str
    temperature_state: str


class EnvironmentPipeline:
    """Own an existing video pipeline and independent CSV sensor streams.

    CSV timestamps are assumed to share the video's playback time origin; this
    association does not verify physical capture synchronization. Stale values
    remain visible, with their age and state, and do not imply failure.
    """

    def __init__(self, video_pipeline: AcquisitionPipeline, gas_path: Union[str, Path],
                 temperature_path: Union[str, Path], *, gas_max_age: Optional[float] = None,
                 temperature_max_age: Optional[float] = None) -> None:
        self.video_pipeline = video_pipeline
        self._gas = None
        self._temperature = None
        self._closed = False
        self._close_error = None
        try:
            self._gas = NumericSensor(gas_path, "gas", ("co_ppm", "h2s_ppm", "oxygen_percent"), max_age=gas_max_age)
            self._temperature = NumericSensor(temperature_path, "temperature", ("temperature_c",), max_age=temperature_max_age)
        except BaseException:
            self.close()
            raise

    def read(self) -> Optional[EnvironmentalObservation]:
        """Read one video observation and its latest causal sensor readings."""
        if self._closed:
            return None
        try:
            video = self.video_pipeline.read()
            if video is None:
                self.close()
                return None
            gas = self._gas.read_at(video.timestamp_seconds)
            temperature = self._temperature.read_at(video.timestamp_seconds)
            return EnvironmentalObservation(video, gas.reading, temperature.reading,
                                            gas.age_seconds, temperature.age_seconds,
                                            gas.state, temperature.state)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Close owned video and numerical sensors."""
        if self._closed:
            if self._close_error is not None:
                raise self._close_error
            return
        self._closed = True
        try:
            try:
                if self._gas is not None:
                    self._gas.close()
            finally:
                try:
                    if self._temperature is not None:
                        self._temperature.close()
                finally:
                    self.video_pipeline.close()
        except (Exception, KeyboardInterrupt) as exc:
            self._close_error = exc
            raise

    def __enter__(self) -> "EnvironmentPipeline":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
