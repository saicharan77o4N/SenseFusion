"""Optional deterministic mission-playback transformations; no source writes."""
from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import json
import math
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .audio_sensor import AudioSelection


class FailureMode(str, Enum):
    UNAVAILABLE = 'unavailable'
    BLACKOUT = 'blackout'
    BLUR = 'blur'
    FROZEN = 'frozen'
    LOW_CONTRAST = 'low_contrast'
    CLIPPING = 'clipping'
    NOISE = 'noise'
    STALE = 'stale'
    INVALID = 'invalid'


ALLOWED = {'rgb': {FailureMode.UNAVAILABLE, FailureMode.BLACKOUT, FailureMode.BLUR, FailureMode.FROZEN},
           'thermal': {FailureMode.UNAVAILABLE, FailureMode.LOW_CONTRAST, FailureMode.FROZEN},
           'audio': {FailureMode.UNAVAILABLE, FailureMode.CLIPPING, FailureMode.NOISE},
           'gas': {FailureMode.UNAVAILABLE, FailureMode.STALE, FailureMode.INVALID},
           'temperature': {FailureMode.UNAVAILABLE, FailureMode.STALE, FailureMode.INVALID}}
PRIORITY = {mode: index for index, mode in enumerate((FailureMode.UNAVAILABLE, FailureMode.INVALID,
    FailureMode.STALE, FailureMode.FROZEN, FailureMode.BLACKOUT, FailureMode.LOW_CONTRAST,
    FailureMode.BLUR, FailureMode.CLIPPING, FailureMode.NOISE))}


class NavigationFailureAdapter(Protocol):
    """Future navigation adapters operate on a reading and mission timestamp."""
    def apply(self, reading: object, timestamp_seconds: float) -> object: ...


@dataclass(frozen=True)
class FailureInterval:
    modality: str
    mode: FailureMode
    start_seconds: float
    end_seconds: float

    def __post_init__(self):
        if self.modality not in ALLOWED or not isinstance(self.mode, FailureMode) or self.mode not in ALLOWED[self.modality]:
            raise ValueError('Unsupported failure modality or mode')
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in (self.start_seconds, self.end_seconds)) or self.end_seconds <= self.start_seconds:
            raise ValueError('Failure intervals must be finite and increasing')


@dataclass(frozen=True)
class ActiveFailure:
    modality: str
    mode: FailureMode
    generation: int
    timestamp_seconds: float


@dataclass(frozen=True)
class RestorationEvent:
    modality: str
    timestamp_seconds: float
    generation: int


@dataclass(frozen=True)
class InjectionState:
    timestamp_seconds: float
    active: tuple
    restorations: tuple
    audio_generation: int
    stream_generations: tuple = ()


class FailureInjector:
    """Apply half-open [start,end) intervals and manual disable at mission time.

    One instance belongs to a nondecreasing replay. Manual changes take effect
    at the supplied mission time, never retroactively. Unavailable wins all
    conflicts; other precedence is fixed by PRIORITY. Configuration labels are
    returned separately and never passed to health/reliability assessors.
    """
    def __init__(self, intervals=(), *, seed=23):
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError('seed must be an unsigned 32-bit integer')
        self.intervals = tuple(intervals)
        if any(not isinstance(i, FailureInterval) for i in self.intervals):
            raise ValueError('Expected FailureInterval objects')
        self.seed = seed
        self._manual_open = {}
        self._manual_history = []
        self._last_time = None
        self._last_manual_time = None
        self._last_modes = {}
        self._generation = {m: 0 for m in ALLOWED}
        self._frames = {}
        self._readings = {}
        self._last_state = None
        self._audio_boundary = None
        self._visual_boundaries = {}
        self._manual_changes = []
        self._manual_cursor = 0
        self._operator_disabled = frozenset()
        self._operator_edges = {}

    def set_operator_overrides(self, disabled, now):
        """Change interactive dropout at the next unprocessed decision."""
        for modality in self._operator_disabled ^ disabled:
            self._operator_edges[modality] = now
            self._readings.pop(modality, None)
        self._operator_disabled = disabled

    def scheduled_failures(self, now):
        result = {}
        for modality in ALLOWED:
            modes = [i.mode for i in self.intervals if i.modality == modality and i.start_seconds <= now < i.end_seconds]
            if modes:
                result[modality] = min(modes, key=PRIORITY.get).value
        return result

    @classmethod
    def from_file(cls, path):
        cfg = json.loads(Path(path).read_text(encoding='utf-8'))
        if cfg.get('schema_version') != 1 or set(cfg) != {'schema_version', 'seed', 'intervals'}:
            raise ValueError('Invalid failure injection configuration')
        intervals = [FailureInterval(i['modality'], FailureMode(i['mode']), i['start_seconds'], i['end_seconds']) for i in cfg['intervals']]
        return cls(intervals, seed=cfg['seed'])

    def disable(self, modality, timestamp_seconds):
        self._manual_time(modality, timestamp_seconds)
        if modality not in self._manual_open:
            self._manual_open[modality] = timestamp_seconds
            self._manual_changes.append((timestamp_seconds, modality, True))

    def enable(self, modality, timestamp_seconds):
        self._manual_time(modality, timestamp_seconds)
        start = self._manual_open.pop(modality, None)
        if start is not None:
            self._manual_changes.append((timestamp_seconds, modality, False))
        if start is not None and timestamp_seconds > start:
            self._manual_history.append(FailureInterval(modality, FailureMode.UNAVAILABLE, start, timestamp_seconds))

    def _manual_time(self, modality, timestamp_seconds):
        if modality not in ALLOWED or isinstance(timestamp_seconds, bool) or not isinstance(timestamp_seconds, (int, float)) or not math.isfinite(timestamp_seconds):
            raise ValueError('Invalid modality or mission time')
        if self._last_time is not None and timestamp_seconds < self._last_time:
            raise ValueError('Manual changes cannot be retroactive')
        if self._last_manual_time is not None and timestamp_seconds < self._last_manual_time:
            raise ValueError('Manual changes must be chronological')
        self._last_manual_time = timestamp_seconds

    def _mode(self, modality, now):
        modes = [i.mode for i in self.intervals + tuple(self._manual_history) if i.modality == modality and i.start_seconds <= now < i.end_seconds]
        if ((modality in self._manual_open and self._manual_open[modality] <= now)
            or (modality in self._operator_disabled and self._operator_edges[modality] <= now)):
            modes.append(FailureMode.UNAVAILABLE)
        return min(modes, key=PRIORITY.get) if modes else None

    def advance(self, now):
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now) or (self._last_time is not None and now < self._last_time):
            raise ValueError('Mission time must be finite and nondecreasing')
        events = []
        pending = []
        while self._manual_cursor < len(self._manual_changes) and self._manual_changes[self._manual_cursor][0] <= now:
            pending.append(self._manual_changes[self._manual_cursor])
            self._manual_cursor += 1
        for modality in ALLOWED:
            previous = self._last_modes.get(modality)
            current = self._mode(modality, now)
            manual = [(t, enabled) for t, m, enabled in pending if m == modality]
            edge = self._operator_edges.get(modality)
            operator_changed = edge is not None and (self._last_time is None or self._last_time < edge) and edge <= now
            crossed = (any((self._last_time is None or self._last_time < edge) and edge <= now
                for i in self.intervals + tuple(self._manual_history) if i.modality == modality for edge in (i.start_seconds, i.end_seconds)) or
                operator_changed or bool(manual) or (modality in self._manual_open and (self._last_time is None or self._last_time < self._manual_open[modality]) and self._manual_open[modality] <= now))
            if current != previous or crossed:
                self._generation[modality] += 1
                if modality == 'audio':
                    edges = [edge for i in self.intervals + tuple(self._manual_history) if i.modality == 'audio'
                             for edge in (i.start_seconds, i.end_seconds) if (self._last_time is None or self._last_time < edge) and edge <= now]
                    if 'audio' in self._manual_open and (self._last_time is None or self._last_time < self._manual_open['audio']) and self._manual_open['audio'] <= now:
                        edges.append(self._manual_open['audio'])
                    edges.extend(t for t, _ in manual)
                    self._audio_boundary = max(edges) if edges else now
                endpoints = sorted({i.end_seconds for i in self.intervals + tuple(self._manual_history)
                    if i.modality == modality and (self._last_time is None or self._last_time < i.end_seconds) and i.end_seconds <= now})
                for endpoint in endpoints:
                    if self._mode(modality, math.nextafter(endpoint, -math.inf)) is not None and self._mode(modality, endpoint) is None:
                        events.append(RestorationEvent(modality, endpoint, self._generation[modality]))
                if previous is not None and current is None and not endpoints:
                    events.append(RestorationEvent(modality, now, self._generation[modality]))
                for stamp, disabled in manual:
                    if not disabled and self._mode(modality, stamp) is None and not any(e.modality == modality and e.timestamp_seconds == stamp for e in events):
                        events.append(RestorationEvent(modality, stamp, self._generation[modality]))
                if modality in ('rgb', 'thermal') and manual:
                    self._visual_boundaries[modality] = max(t for t, _ in manual)
                if modality in ('rgb', 'thermal') and (current != previous or manual or operator_changed):
                    self._frames.pop(modality, None)
            self._last_modes[modality] = current
        self._last_time = now
        active = tuple(ActiveFailure(m, mode, self._generation[m], now) for m, mode in self._last_modes.items() if mode is not None)
        self._last_state = InjectionState(now, active, tuple(events), self._generation['audio'], tuple(sorted(self._generation.items())))
        return self._last_state

    def apply_mission(self, mission, now, *, thermal_offset=0.0):
        state = self.advance(now)
        env = mission.environment
        frames = dict(env.video.frames)
        for modality in ('rgb', 'thermal'):
            frame = frames.get(modality)
            mode = self._last_modes[modality]
            adjusted_time = None if frame is None else frame.timestamp_seconds + (thermal_offset if modality == 'thermal' else 0.)
            if mode is FailureMode.UNAVAILABLE or (frame is not None and (
                (modality in self._visual_boundaries and adjusted_time <= self._visual_boundaries[modality])
                or adjusted_time < self._operator_edges.get(modality, -math.inf))):
                frames[modality] = None
            elif frame is not None and mode is not None:
                data = frame.frame
                if mode is FailureMode.FROZEN:
                    if modality not in self._frames: self._frames[modality] = data.copy()
                    transformed = self._frames[modality].copy()
                elif mode is FailureMode.BLACKOUT: transformed = np.zeros_like(data)
                elif mode is FailureMode.BLUR: transformed = cv2.GaussianBlur(data, (31, 31), 0)
                elif mode is FailureMode.LOW_CONTRAST: transformed = np.full_like(data, 128)
                revision = f'{getattr(frame, "content_revision", "")}|{modality}:{mode.value}:{self._generation[modality]}'
                frames[modality] = replace(frame, frame=transformed, content_revision=revision)
        video = replace(env.video, frames=frames)
        updates = {'video': video}
        for modality in ('gas', 'temperature'):
            reading = getattr(env, modality)
            mode = self._last_modes[modality]
            predates_override = reading is not None and reading.timestamp_seconds < self._operator_edges.get(modality, -math.inf)
            if mode is None and reading is not None and not predates_override:
                self._readings[modality] = reading
            if mode is FailureMode.UNAVAILABLE or predates_override:
                updates.update({modality: None, modality + '_age_seconds': None, modality + '_state': 'unavailable'})
            elif mode is FailureMode.STALE:
                old = self._readings.get(modality)
                updates.update({modality: old, modality + '_age_seconds': None if old is None else video.timestamp_seconds - old.timestamp_seconds,
                                modality + '_state': 'stale' if old is not None else 'unavailable'})
            elif mode is FailureMode.INVALID and reading is not None:
                updates[modality] = replace(reading, measurements={k: float('nan') for k in reading.measurements})
        env = replace(env, **updates)
        selection = self.apply_audio(AudioSelection(mission.audio, mission.audio_age_seconds, mission.audio_state, mission.audio_is_new), now)
        return replace(mission, environment=env, audio=selection.window, audio_age_seconds=selection.age_seconds,
                       audio_state=selection.state, audio_is_new=selection.is_new), state

    def apply_audio(self, selection, now):
        if selection is None or selection.window is None:
            return selection
        w = selection.window
        if self._mode('audio', now) is FailureMode.UNAVAILABLE:
            return AudioSelection(None, None, 'unavailable', False)
        start, end = w.mission_start_timestamp, w.mission_end_timestamp
        if start < self._operator_edges.get('audio', -math.inf):
            return AudioSelection(None, None, 'unavailable', False)
        if self._audio_boundary is not None and end <= self._audio_boundary:
            return AudioSelection(None, None, 'unavailable', False)
        intervals = [i for i in self.intervals + tuple(self._manual_history) if i.modality == 'audio' and i.start_seconds < end and i.end_seconds > start]
        if 'audio' in self._manual_open and self._manual_open['audio'] < end:
            return AudioSelection(None, None, 'unavailable', False)
        if any(i.mode is FailureMode.UNAVAILABLE for i in intervals):
            return AudioSelection(None, None, 'unavailable', False)
        if not intervals:
            if self._mode('audio', now) is not None:
                return AudioSelection(None, None, 'unavailable', False)
            return selection
        samples = w.samples.copy()
        sample_times = start + np.arange(samples.size, dtype=np.float64) / w.sample_rate
        assigned = np.zeros(samples.size, dtype=bool)
        for interval in sorted(intervals, key=lambda i: (PRIORITY[i.mode], i.start_seconds, i.end_seconds)):
            mask = (sample_times >= interval.start_seconds) & (sample_times < interval.end_seconds) & ~assigned
            if interval.mode is FailureMode.CLIPPING:
                samples[mask] = np.where(samples[mask] < 0, -1., 1.)
            elif interval.mode is FailureMode.NOISE:
                # Per-sample deterministic random field, invariant to context window size.
                idx = np.rint((sample_times[mask] - w.timeline_offset) * w.sample_rate).astype(np.int64).astype(np.uint64)
                x = idx + np.uint64(self.seed) + np.uint64(0x9e3779b97f4a7c15)
                x = (x ^ (x >> np.uint64(30))) * np.uint64(0xbf58476d1ce4e5b9)
                x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94d049bb133111eb)
                x = x ^ (x >> np.uint64(31))
                noise = ((x >> np.uint64(40)).astype(np.float64) / 2**24 - .5) * .6
                samples[mask] = np.clip(samples[mask] + noise, -1., 1.)
            assigned |= mask
        samples.flags.writeable = False
        signature = hashlib.sha256(repr((w.content_revision, self.seed, tuple(intervals))).encode()).hexdigest()[:16]
        return replace(selection, window=replace(w, samples=samples, content_revision=signature))
