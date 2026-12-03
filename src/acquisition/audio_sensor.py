"""Causal streaming acquisition of overlapping PCM16 audio windows."""

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Mapping, Optional, Union
import wave

import numpy as np


@dataclass(frozen=True)
class AudioWindow:
    """Mono samples and source-relative timestamps; offset maps to mission time."""

    sensor_id: str
    window_id: str
    start_timestamp: float
    end_timestamp: float
    sample_rate: int
    samples: np.ndarray
    provenance: Mapping[str, str]
    timeline_offset: float
    content_revision: str = ""

    @property
    def mission_start_timestamp(self) -> float:
        return self.start_timestamp + self.timeline_offset

    @property
    def mission_end_timestamp(self) -> float:
        return self.end_timestamp + self.timeline_offset


@dataclass(frozen=True)
class AudioSelection:
    window: Optional[AudioWindow]
    age_seconds: Optional[float]
    state: str  # unavailable, new, previous, stale
    is_new: bool


class AudioSensor:
    """Stream the latest complete causal window on nondecreasing queries.

    PCM16 mono and stereo are supported; stereo is averaged to mono. Windows
    retain source-relative times. The configured offset is added for comparison
    with mission time. Incomplete final windows are not emitted. With a query
    that skips several windows, only the latest is returned. The caller should
    consume windows promptly if every window is needed.
    """

    def __init__(self, path: Union[str, Path], sensor_id: str = "audio", *,
                 window_duration: float = 1.0, hop_duration: float = 0.5,
                 timeline_offset: float = 0.0, provenance: Optional[Mapping[str, str]] = None,
                 max_age: Optional[float] = None) -> None:
        if not sensor_id or not all(math.isfinite(x) for x in (window_duration, hop_duration, timeline_offset)) or window_duration <= 0 or hop_duration <= 0:
            raise ValueError("Invalid sensor ID, window, hop, or timeline offset")
        if max_age is not None and (not math.isfinite(max_age) or max_age < 0):
            raise ValueError("Maximum age must be finite and non-negative")
        self.sensor_id = sensor_id
        self.path = Path(path).resolve(strict=True)
        self.timeline_offset = timeline_offset
        self.provenance = dict(provenance or {})
        self.max_age = max_age
        self._closed = False
        self._last_query = None
        self._current = None
        self._next_start = 0
        try:
            self._wav = wave.open(str(self.path), "rb")
            self.sample_rate = self._wav.getframerate()
            self.channels = self._wav.getnchannels()
            if self._wav.getcomptype() != "NONE" or self._wav.getsampwidth() != 2 or self.channels not in (1, 2) or self.sample_rate <= 0:
                raise ValueError("Expected uncompressed PCM16 mono or stereo WAV with a valid sample rate")
            self._total = self._wav.getnframes()
            if self._total <= 0:
                raise ValueError("WAV contains no audio frames")
            self._window_size = self._samples_for(window_duration)
            self._hop_size = self._samples_for(hop_duration)
        except BaseException:
            self.close()
            raise

    def _samples_for(self, duration: float) -> int:
        exact = duration * self.sample_rate
        count = round(exact)
        if count < 1 or not math.isclose(exact, count, rel_tol=0, abs_tol=1e-7):
            raise ValueError("Window and hop durations must be whole numbers of samples")
        return count

    def _read_samples(self, count: int) -> np.ndarray:
        raw = self._wav.readframes(count)
        if len(raw) != count * self.channels * 2:
            raise ValueError("Truncated WAV audio data")
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32).reshape(-1, self.channels)
        return samples.mean(axis=1) / 32768.0

    def _advance(self) -> None:
        start = self._next_start
        if self._current is None:
            samples = self._read_samples(self._window_size)
        elif self._hop_size < self._window_size:
            # Keep the existing overlapping samples; only decode the new tail.
            samples = np.concatenate((self._current.samples[self._hop_size:], self._read_samples(self._hop_size)))
        else:
            if self._hop_size > self._window_size:
                self._wav.setpos(start)
            samples = self._read_samples(self._window_size)
        samples.flags.writeable = False
        identifier = f"{self.path}|{self.sensor_id}|{start}|{self._window_size}|{self.sample_rate}"
        self._current = AudioWindow(self.sensor_id, identifier, start / self.sample_rate,
                                    (start + self._window_size) / self.sample_rate,
                                    self.sample_rate, samples, dict(self.provenance), self.timeline_offset)
        self._next_start += self._hop_size

    def read_at(self, mission_timestamp: float) -> AudioSelection:
        """Return the latest complete window and its age, never future audio."""
        if self._closed:
            raise ValueError("Audio sensor is closed")
        if not math.isfinite(mission_timestamp):
            raise ValueError("Mission timestamp must be finite")
        if self._last_query is not None and mission_timestamp < self._last_query:
            raise ValueError("Mission timestamps must be nondecreasing")
        self._last_query = mission_timestamp
        old = self._current
        try:
            while (self._next_start + self._window_size <= self._total and
                   (self._next_start + self._window_size) / self.sample_rate + self.timeline_offset <= mission_timestamp):
                self._advance()
        except Exception:
            self.close()
            raise
        if self._current is None:
            return AudioSelection(None, None, "unavailable", False)
        age = mission_timestamp - self._current.mission_end_timestamp
        is_new = self._current is not old
        state = "stale" if self.max_age is not None and age > self.max_age else ("new" if is_new else "previous")
        return AudioSelection(self._current, age, state, is_new)

    def close(self) -> None:
        """Release the WAV stream."""
        if not self._closed:
            self._closed = True
            if hasattr(self, "_wav"):
                self._wav.close()

    def __enter__(self) -> "AudioSensor":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
