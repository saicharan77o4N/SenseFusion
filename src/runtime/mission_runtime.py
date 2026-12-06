"""Cooperative mission lifecycle for one source and one replay clock at a time.

The caller serializes operations. No worker threads, wall-clock pacing, flight
commands or implicit merging of recorded and simulated missions occur here.
"""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import Enum
import json
from typing import Callable, Protocol
from uuid import uuid4

from src.rescue.models import MissionIdentity


def validate_report_identity(report: Mapping, *, mission: MissionIdentity, timestamp_ns: int) -> None:
    """Require a structured report's own identity to match the live decision."""
    if not isinstance(mission, MissionIdentity) or type(timestamp_ns) is not int or timestamp_ns < 0:
        raise ValueError('Expected a mission identity and nonnegative decision timestamp')
    if not isinstance(report, Mapping):
        raise TypeError('Expected a report mapping')
    identity = report.get('mission')
    if (not isinstance(identity, Mapping) or type(identity.get('synthetic')) is not bool
            or identity != asdict(mission)):
        raise ValueError('Report mission or clock mismatch')
    report_time = report.get('timestamp_ns')
    if type(report_time) is not int or report_time != timestamp_ns:
        raise ValueError('Report is not for the current decision')


def _check_json_keys(value):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError('JSON mapping keys must be strings')
            _check_json_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_json_keys(item)


class MissionMode(str, Enum):
    RECORDED_PERCEPTION = 'recorded_perception'
    RECORDED_NAVIGATION = 'recorded_navigation'
    SYNTHETIC = 'synthetic'


class RuntimeState(str, Enum):
    IDLE = 'idle'
    RUNNING = 'running'
    PAUSED = 'paused'
    COMPLETED = 'completed'
    STOPPED = 'stopped'
    FAILED = 'failed'


@dataclass(frozen=True)
class MissionDefinition:
    mission_id: str
    mode: MissionMode

    def __post_init__(self):
        if not isinstance(self.mission_id, str) or not self.mission_id.strip():
            raise ValueError('Mission ID must be nonempty')
        if not isinstance(self.mode, MissionMode):
            raise TypeError('Expected MissionMode')

    @property
    def time_basis(self):
        return ('recorded_epoch_ns' if self.mode is MissionMode.RECORDED_NAVIGATION
                else 'mission_relative_ns')


@dataclass(frozen=True)
class MissionSample:
    mission: MissionIdentity
    timestamp_ns: int
    data: dict


class MissionSource(Protocol):
    """One fresh adapter instance per run; owns acquisition and processing.

    advance emits the next decision (or None at normal EOF). assess consumes
    the exact most recent live sample, not a reconstructed JSON snapshot.
    Both return MissionSample with the run identity and decision timestamp.
    Validate controller reports with validate_report_identity before wrapping.
    """
    def advance(self) -> MissionSample | None: ...
    def assess(self, sample: MissionSample) -> MissionSample: ...
    def close(self) -> None: ...


class MissionRuntime:
    """Explicit lifecycle, detached JSON payloads and current-only assessments."""
    _ACTIVE = (RuntimeState.RUNNING, RuntimeState.PAUSED)

    def __init__(self, definition: MissionDefinition,
                 factory: Callable[[MissionIdentity], MissionSource], *,
                 assessment_interval_ns=1_000_000_000,
                 max_tick_bytes=512 * 1024, max_report_bytes=16 * 1024 * 1024,
                 cache_tick_json=False):
        if not isinstance(definition, MissionDefinition) or not callable(factory):
            raise TypeError('Expected mission definition and source factory')
        for value in (assessment_interval_ns, max_tick_bytes, max_report_bytes):
            if type(value) is not int or value <= 0:
                raise ValueError('Interval and payload limits must be positive integers')
        self.definition = definition
        self._factory = factory
        self._interval = assessment_interval_ns
        self._max_tick = max_tick_bytes
        self._max_report = max_report_bytes
        self._cache_tick_json = cache_tick_json
        self._source = None
        self._mission = None
        self._state = RuntimeState.IDLE
        self._live = None
        self._current = None
        self._first_ns = self._last_ns = self._last_assessment_ns = None
        self._ticks = 0
        self._errors = []
        self._cleanup_failed = False
        self._duration_ns = None

    @property
    def state(self):
        return self._state

    @property
    def mission(self):
        return self._mission

    @property
    def cached_tick_json(self):
        return self._cache_tick_json

    @property
    def assessment_due(self):
        return (self._state in self._ACTIVE and self._last_ns is not None and
                (self._last_assessment_ns is None or
                 self._last_ns - self._last_assessment_ns >= self._interval))

    @staticmethod
    def _encode(data, limit):
        if not isinstance(data, dict):
            raise TypeError('Payload must be a JSON-compatible dictionary')
        _check_json_keys(data)
        encoded = json.dumps(data, allow_nan=False, separators=(',', ':'), ensure_ascii=True)
        if len(encoded) > limit:  # ensure_ascii makes the character count the byte count.
            raise ValueError('Payload exceeds configured byte limit')
        return encoded

    @staticmethod
    def _detached(data, limit):
        return json.loads(MissionRuntime._encode(data, limit))

    def _check_sample(self, sample, *, assessment=False):
        if not isinstance(sample, MissionSample) or sample.mission != self._mission:
            raise ValueError('Sample mission or clock mismatch')
        t = sample.timestamp_ns
        if type(t) is not int or t < 0:
            raise ValueError('Expected nonnegative integer nanoseconds')
        if assessment:
            if t != self._last_ns:
                raise ValueError('Assessment is not for the current decision')
            if isinstance(sample.data, dict) and sample.data.get('assessment_status') == 'current_tick_only':
                validate_report_identity(sample.data, mission=self._mission, timestamp_ns=self._last_ns)
        elif self._last_ns is not None and t <= self._last_ns:
            raise ValueError('Decision timestamps must strictly advance')
        if self._cache_tick_json and not assessment:
            return self._encode(sample.data, self._max_tick)
        return self._detached(sample.data, self._max_report if assessment else self._max_tick)

    def _error(self, stage, exc):
        self._errors.append(dict(stage=stage, type=type(exc).__name__, message=str(exc)))

    def _finish(self, state):
        source = self._source
        if source is not None:
            self._cleanup_failed = True
        self._state = state
        # Never expose the last live payload as current after EOF/stop/failure.
        self._live = self._current = self._source = None
        if source is not None:
            try:
                source.close()
            except (Exception, KeyboardInterrupt) as exc:
                self._error('close', exc)
                self._state = RuntimeState.FAILED
                if isinstance(exc, KeyboardInterrupt):
                    raise
            else:
                self._cleanup_failed = False

    def _fail(self, stage, exc):
        self._error(stage, exc)
        try:
            self._finish(RuntimeState.FAILED)
        except KeyboardInterrupt:
            # When processing was already interrupted, keep its interrupt
            # primary. The cleanup interrupt is recorded by _finish().
            if not isinstance(exc, KeyboardInterrupt):
                raise

    def start(self, *, paused=False):
        if type(paused) is not bool:
            raise TypeError('paused must be a boolean')
        if self._state in self._ACTIVE:
            raise RuntimeError('Mission already active; use restart or stop')
        if self._cleanup_failed:
            raise RuntimeError('Previous source cleanup failed; investigate before reopening')
        self._mission = MissionIdentity(self.definition.mission_id,
            f'{self.definition.time_basis}:{uuid4().hex}',
            self.definition.mode is MissionMode.SYNTHETIC)
        self._live = self._current = None
        self._first_ns = self._last_ns = self._last_assessment_ns = None
        self._ticks = 0
        self._errors = []
        self._duration_ns = None
        try:
            self._source = self._factory(self._mission)
            if not all(callable(getattr(self._source, n, None)) for n in ('advance', 'assess', 'close')):
                raise TypeError('Factory must return a MissionSource')
            reported_duration = getattr(self._source, 'duration_ns', None)
            if type(reported_duration) is int and reported_duration > 0:
                self._duration_ns = reported_duration
            self._state = RuntimeState.PAUSED if paused else RuntimeState.RUNNING
        except (Exception, KeyboardInterrupt) as exc:
            if isinstance(exc, KeyboardInterrupt) and self._source is None:
                self._cleanup_failed = True
            self._fail('start', exc)
            if isinstance(exc, KeyboardInterrupt):
                raise
        return self.snapshot()

    def pause(self):
        if self._state is not RuntimeState.RUNNING:
            raise RuntimeError('Only a running mission can pause')
        self._state = RuntimeState.PAUSED
        return self.snapshot()

    def resume(self):
        if self._state is not RuntimeState.PAUSED:
            raise RuntimeError('Only a paused mission can resume')
        self._state = RuntimeState.RUNNING
        return self.snapshot()

    def _advance(self, *, encoded_current=False):
        try:
            sample = self._source.advance()
            if sample is not None:
                payload = self._check_sample(sample)
                if self._first_ns is None:
                    self._first_ns = sample.timestamp_ns
                self._last_ns = sample.timestamp_ns
                self._ticks += 1
                self._live, self._current = sample, payload
                reported_duration = getattr(self._source, 'duration_ns', None)
                if type(reported_duration) is int and reported_duration > 0:
                    self._duration_ns = reported_duration
        except (Exception, KeyboardInterrupt) as exc:
            self._fail('advance', exc)
            if isinstance(exc, KeyboardInterrupt):
                raise
        else:
            if sample is None:
                self._finish(RuntimeState.COMPLETED)
        return self.snapshot(encoded_current=True) if encoded_current else self.snapshot()

    def poll(self, *, encoded_current=False):
        """Process exactly one decision while running; caller owns pacing."""
        if self._state is not RuntimeState.RUNNING:
            raise RuntimeError('poll requires a running mission')
        return self._advance(encoded_current=encoded_current)

    def step(self):
        """Process exactly one decision while paused, remaining paused unless terminal."""
        if self._state is not RuntimeState.PAUSED:
            raise RuntimeError('step requires a paused mission')
        return self._advance()

    def assess(self):
        """Request a fresh report at the current live decision, never a cached report.

        Returns None and transitions to failed on source/contract failure;
        inspect snapshot()['errors']. Invalid lifecycle calls raise RuntimeError.
        """
        if self._state not in self._ACTIVE or self._live is None:
            raise RuntimeError('Assessment requires a current live decision')
        try:
            sample = self._source.assess(self._live)
            payload = self._check_sample(sample, assessment=True)
            self._last_assessment_ns = self._last_ns
            return dict(schema_version=1, mission=asdict(self._mission),
                        timestamp_ns=self._last_ns, runtime_state=self._state.value,
                        assessment_status='current_tick_only', data=payload)
        except (Exception, KeyboardInterrupt) as exc:
            self._fail('assess', exc)
            if isinstance(exc, KeyboardInterrupt):
                raise
            return None

    def stop(self):
        if self._state in self._ACTIVE:
            self._finish(RuntimeState.STOPPED)
        return self.snapshot()

    def restart(self, *, paused=False):
        if type(paused) is not bool:
            raise TypeError('paused must be a boolean')
        if self._state in self._ACTIVE:
            self.stop()
            if self._cleanup_failed:
                return self.snapshot()
        return self.start(paused=paused)

    def snapshot(self, *, encoded_current=False):
        """Lightweight UI state; deliberately contains no retained assessment."""
        current = None
        if self._current is not None:
            if self._cache_tick_json:
                current = self._current if encoded_current else json.loads(self._current)
            else:
                current = self._detached(self._current, self._max_tick)
        snapshot = dict(schema_version=1, state=self._state.value,
                    mission=None if self._mission is None else asdict(self._mission),
                    mission_id=self.definition.mission_id, mode=self.definition.mode.value,
                    time_basis=self.definition.time_basis, processed_ticks=self._ticks,
                    last_timestamp_ns=self._last_ns,
                    elapsed_ns=None if self._first_ns is None else self._last_ns-self._first_ns,
                    current=current, assessment_due=self.assessment_due,
                    assessment_status='not_included', cleanup_uncertain=self._cleanup_failed,
                    errors=[dict(e) for e in self._errors])
        alignment = getattr(self._source, 'recording_alignment', None)
        if self._duration_ns is not None:
            snapshot['duration_ns'] = self._duration_ns
        if alignment is not None and self._state in self._ACTIVE:
            snapshot['recording_alignment'] = alignment()
        return snapshot

    def video_frames(self):
        """Read presentation-only frame references for the exact live sample."""
        if self._live is not None and self._state in self._ACTIVE:
            read = getattr(self._source, 'video_frames', None)
            if read is not None:
                return read(self._live)
        return ()

    @property
    def controllable_sensors(self):
        return getattr(self._source, 'controllable_sensors', ())

    def set_operator_overrides(self, disabled):
        if self._state not in self._ACTIVE or not disabled.issubset(self.controllable_sensors):
            raise RuntimeError('Operator overrides require supported sensors on an active mission')
        self._source.set_operator_overrides(disabled)

    def scheduled_sensor_failures(self, relative_ns):
        schedule = getattr(self._source, 'scheduled_failures', None)
        return {} if schedule is None else schedule(relative_ns)

    def next_decision_timestamp_ns(self):
        """Read an optional exact publication schedule without advancing the source."""
        if self._state in self._ACTIVE:
            schedule = getattr(self._source, 'next_decision_timestamp_ns', None)
            if schedule is not None:
                timestamp = schedule()
                if (type(timestamp) is int and timestamp >= 0
                        and (self._last_ns is None or timestamp > self._last_ns)):
                    return timestamp
        return None
