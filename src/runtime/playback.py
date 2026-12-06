"""Cooperative playback pacing for a single, exclusively owned MissionRuntime."""

from copy import deepcopy
from functools import wraps
import json
from threading import Lock
from time import monotonic_ns

from .mission_runtime import RuntimeState, validate_report_identity
from .sensor_controls import SensorControls


_RATIOS = {0.5: (1, 2), 1: (1, 1), 2: (2, 1), 4: (4, 1)}


def _speed(value):
    if value is not None and (type(value) not in (int, float) or value not in _RATIOS):
        raise ValueError("Playback speed must be 0.5, 1, 2, 4 or None for unpaced")
    return value


def _serialized(method):
    @wraps(method)
    def invoke(self, *args, **kwargs):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Another playback operation is in progress")
        try:
            return method(self, *args, **kwargs)
        finally:
            self._lock.release()
    return invoke


def browser_payload(value):
    """Copy a JSON payload, encoding integer fields named *_ns as decimal strings."""
    def convert(item, nanos=False):
        if isinstance(item, dict):
            return {key: convert(child, nanos or key.endswith("_ns")) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [convert(child, nanos) for child in item]
        return str(item) if nanos and type(item) is int else item

    return convert(value)


class PlaybackController:
    """Poll cooperatively. The caller owns idle waits and assessment dispatch."""

    def __init__(self, runtime, *, speed=1, clock=monotonic_ns, bounded_catchup=False, catchup_floor_percent=80):
        if runtime.state is not RuntimeState.IDLE:
            raise ValueError("Playback requires exclusive ownership of an idle runtime")
        self._runtime = runtime
        self._speed = _speed(speed)
        self._clock = clock
        self._bounded_catchup = bounded_catchup
        if type(catchup_floor_percent) is not int or not 1 <= catchup_floor_percent <= 100:
            raise ValueError('Catch-up floor must be an integer percent from 1 to 100')
        self._catchup_floor_percent = catchup_floor_percent
        self._encoded_fire = runtime.definition.mode.value == "recorded_perception" and runtime.cached_tick_json
        self._lock = Lock()
        self._last_clock = None
        self._visible = runtime.snapshot()
        self._reset()

    def _reset(self):
        self._sensor_controls = SensorControls(self._runtime.controllable_sensors)
        self._scheduled_failures = {}
        self._decoded = None
        self._staged = None
        self._visible_video = self._staged_video = ()
        self._wall_anchor = self._source_anchor = self._release_wall = None
        self._assessment_key = None
        self._assessment_invalidated = False
        self._assessment_revision = 0
        self._assessment_count = self._assessment_wall_ns = 0
        self._last_lateness_ns = 0

    def _now(self):
        now = self._clock()
        if type(now) is not int or now < 0 or (self._last_clock is not None and now < self._last_clock):
            raise ValueError("Playback clock must supply nondecreasing integer nanoseconds")
        self._last_clock = now
        return now

    def _reanchor(self, now):
        self._wall_anchor = self._release_wall = now
        self._source_anchor = self._visible["last_timestamp_ns"]
        self._last_lateness_ns = 0

    def _scaled(self, source_delta):
        numerator, denominator = _RATIOS[self._speed]
        return (source_delta * denominator + numerator - 1) // numerator

    def _deadline(self):
        if self._speed is None or self._source_anchor is None:
            return None
        timestamp = (self._staged["last_timestamp_ns"] if self._staged is not None
                     else self._runtime.next_decision_timestamp_ns())
        if timestamp is None:
            return None
        delta = timestamp - self._visible["last_timestamp_ns"]
        if self._bounded_catchup:
            ideal = self._wall_anchor + self._scaled(timestamp - self._source_anchor)
            earliest = self._release_wall + (self._catchup_floor_percent * self._scaled(delta) + 99) // 100
            return max(ideal, earliest)
        return self._release_wall + self._scaled(delta)

    def _identity(self):
        mission = self._visible["mission"]
        return None if mission is None else (mission["mission_id"], mission["clock_id"], self._visible["last_timestamp_ns"])

    def _relative_time(self):
        current = self._visible["current"]
        if current is None:
            return None
        fallback = (self._visible["elapsed_ns"] if self._visible["time_basis"] == "recorded_epoch_ns"
                    else self._visible["last_timestamp_ns"])
        return current.get("relative_timestamp_ns", fallback) if isinstance(current, dict) else fallback

    def _published_current(self):
        current = self._visible["current"]
        if not isinstance(current, str):
            return current
        if self._decoded is None or self._decoded[0] is not current:
            self._decoded = current, json.loads(current)
        return self._decoded[1]

    def _assessment_blocked_reason(self):
        if self._staged is not None:
            return "unpublished_decision_staged"
        if self._visible.get("pending_return_control"):
            return "return_control_pending"
        if self._visible["current"] is None or self._visible["state"] not in ("paused", "running"):
            return "no_live_decision"
        return None

    def _assessment_due(self):
        return self._assessment_blocked_reason() is None and (
            self._assessment_invalidated or
            (self._visible["assessment_due"] and self._assessment_key != self._identity())
        )

    def _status(self, action=None, *, compact=False):
        now = self._now()
        state = self._visible["state"]
        deadline = self._deadline() if state == "running" else None
        wall = None if self._wall_anchor is None else self._release_wall - self._wall_anchor
        progress = None if self._source_anchor is None else self._visible["last_timestamp_ns"] - self._source_anchor
        visible = self._visible
        if compact and visible["current"] is not None:
            # The control client only needs the presence of a published sample.
            visible = {**visible, "current": {}}
        elif isinstance(visible["current"], str):
            visible = {**visible, "current": self._published_current()}
        return {
            "schema_version": 1, "runtime": deepcopy(visible), "requested_speed": self._speed,
            "achieved_speed": progress / wall if wall and progress is not None else None,
            "last_release_lag_ns": self._last_lateness_ns if self._speed is not None else None,
            "wait_ns": max(0, deadline - now) if deadline is not None else 0,
            "assessment_due": self._assessment_due(), "assessment_count": self._assessment_count,
            "assessment_blocked_reason": self._assessment_blocked_reason(),
            "assessment_revision": self._assessment_revision,
            "assessment_wall_ns": self._assessment_wall_ns,
            "sensor_controls": (None if visible["mission"] is None else
                                self._sensor_controls.status(dict(self._scheduled_failures))),
            "acknowledgement": None if action is None else {"action": action, "state": state},
        }

    def _terminal(self, snapshot):
        if self._staged is not None or (
            self._visible["state"] in ("completed", "stopped", "failed")
            and snapshot["state"] in ("completed", "stopped", "failed")
            and self._visible["mission"] == snapshot["mission"]
        ):
            # Discard unpublished time and counts as well as unpublished evidence.
            for field in ("last_timestamp_ns", "elapsed_ns", "processed_ticks"):
                snapshot[field] = self._visible[field]
        self._staged = None
        self._decoded = None
        self._visible_video = self._staged_video = ()
        self._visible = snapshot
        if snapshot["state"] in ("completed", "stopped", "failed"):
            self._sensor_controls.finish()
            self._scheduled_failures = {}

    def _open(self, operation, action, paused):
        previous_mission = self._visible["mission"]
        try:
            snapshot = operation(paused=paused)
        except KeyboardInterrupt:
            snapshot = self._runtime.snapshot()
            if snapshot["mission"] != previous_mission:
                self._reset()
            self._terminal(snapshot)
            raise
        if snapshot["mission"] != previous_mission:
            self._reset()
        self._terminal(snapshot)
        return self._status(action)

    @_serialized
    def start(self, *, paused=False):
        return self._open(self._runtime.start, "start", paused)

    @_serialized
    def restart(self, *, paused=False):
        return self._open(self._runtime.restart, "restart", paused)

    def _set_state(self, operation):
        updated = operation()
        if self._staged is None:
            self._visible = updated
        else:
            self._visible["state"] = updated["state"]

    @_serialized
    def pause(self):
        self._set_state(self._runtime.pause)
        return self._status("pause")

    @_serialized
    def resume(self):
        self._set_state(self._runtime.resume)
        self._reanchor(self._now())
        return self._status("resume")

    @_serialized
    def set_speed(self, speed):
        self._speed = _speed(speed)
        self._reanchor(self._now())
        return self._status("set_speed")

    @_serialized
    def stop(self):
        try:
            result = self._runtime.stop()
        except KeyboardInterrupt:
            self._terminal(self._runtime.snapshot())
            raise
        self._terminal(result)
        return self._status("stop")

    def _advance(self, *, step):
        expected = RuntimeState.PAUSED if step else RuntimeState.RUNNING
        if self._runtime.state is not expected:
            raise RuntimeError(f"Playback requires a {expected.value} mission")
        if self._staged is None:
            # Scheduled replay can wait before acquisition, keeping the exact
            # visible tick assessable. Unscheduled sources retain staging.
            deadline = self._deadline() if not step else None
            if deadline is not None and self._now() < deadline:
                return
            try:
                self._sensor_controls.acquire(self._runtime.set_operator_overrides)
                if step:
                    snapshot = self._runtime.step()
                elif self._encoded_fire:
                    snapshot = self._runtime.poll(encoded_current=True)
                else:
                    snapshot = self._runtime.poll()
            except KeyboardInterrupt:
                self._terminal(self._runtime.snapshot())
                raise
            if snapshot["current"] is None:
                self._terminal(snapshot)
                return
            self._staged = snapshot
            self._staged_video = self._runtime.video_frames()
        now = self._now()
        deadline = self._deadline()
        if not step and deadline is not None and now < deadline:
            return
        self._visible, self._staged = self._staged, None
        self._decoded = None
        self._visible_video, self._staged_video = self._staged_video, ()
        self._visible["state"] = expected.value
        relative_ns = self._relative_time()
        self._sensor_controls.publish(self._visible["last_timestamp_ns"], relative_ns)
        self._scheduled_failures = self._runtime.scheduled_sensor_failures(relative_ns)
        if self._source_anchor is None or step:
            self._reanchor(now)
        elif self._speed is not None:
            ideal_due = self._wall_anchor + self._scaled(self._visible["last_timestamp_ns"] - self._source_anchor)
            self._last_lateness_ns = max(0, now - ideal_due)
        self._release_wall = now

    @_serialized
    def poll(self, *, compact=False, batch=False):
        use_batch = (batch and compact and self._bounded_catchup
                     and not self._assessment_due()
                     and not self._visible.get("pending_return_control"))
        limit = 4 if use_batch else 1
        started = monotonic_ns()
        for index in range(limit):
            if index and (self._assessment_due() or self._visible.get("pending_return_control")
                          or monotonic_ns() - started >= 60_000_000):
                break
            previous = self._visible["last_timestamp_ns"]
            transition = self._sensor_controls.requested != self._sensor_controls.effective
            self._advance(step=False)
            if (transition or self._visible["state"] != "running" or self._staged is not None
                    or self._visible["last_timestamp_ns"] == previous):
                break
        return self._status(compact=compact)

    @_serialized
    def step(self):
        self._advance(step=True)
        return self._status("step")

    @_serialized
    def seek(self, target_ns, *, publish):
        """Replay a zero-based source with an exact acquisition schedule."""
        state = self._visible['state']
        if state not in ('running', 'paused', 'completed') or self._staged is not None:
            raise RuntimeError('Seeking requires an active or completed scheduled replay')
        current = self._visible['last_timestamp_ns']
        if state == 'completed' or (current is not None and target_ns < current):
            self._open(self._runtime.restart, 'seek', True)
        elif state == 'running':
            self._set_state(self._runtime.pause)
        while self._runtime.state is RuntimeState.PAUSED:
            upcoming = self._runtime.next_decision_timestamp_ns()
            if upcoming is None or upcoming > target_ns:
                break
            self._advance(step=True)
            if self._visible['current'] is not None:
                publish(self._runtime.mission, upcoming, self._published_current(), self._visible_video)
        if self._runtime.state is not RuntimeState.PAUSED:
            errors = self._visible['errors']
            raise RuntimeError(errors[-1]['message'] if errors else 'Unable to restore the requested mission state')
        self._invalidate()
        if state == 'running':
            self._set_state(self._runtime.resume)
        self._reanchor(self._now())
        return self._status('seek', compact=True)

    @_serialized
    def assess(self, *, force=False):
        if type(force) is not bool:
            raise TypeError("force must be a boolean")
        if self._assessment_blocked_reason() is not None:
            return None
        key = self._identity()
        if not force and not self._assessment_due():
            return None
        started = self._now()
        try:
            report = self._runtime.assess()
        finally:
            self._assessment_count += 1
            self._assessment_wall_ns += self._now() - started
            self._visible = self._runtime.snapshot()
            if self._visible["current"] is None:
                self._terminal(self._visible)
        if report is not None:
            validate_report_identity(report, mission=self._runtime.mission, timestamp_ns=key[-1])
            self._assessment_key = key
            self._assessment_invalidated = False
            report = {**report, "assessment_revision": self._assessment_revision}
        return report

    def _invalidate(self):
        self._assessment_invalidated = True
        self._assessment_revision += 1

    @_serialized
    def invalidate_assessment(self):
        self._invalidate()
        return self._status("invalidate_assessment")

    def _return_control(self, action):
        if self._staged is not None:
            raise RuntimeError("Publish the staged tick before queueing a return control")
        operation = getattr(self._runtime, action, None)
        if operation is None:
            raise RuntimeError("This mission does not support return controls")
        self._visible = operation()
        self._invalidate()
        return self._status(action)

    @_serialized
    def request_return(self):
        return self._return_control("request_return")

    @_serialized
    def cancel_return(self):
        return self._return_control("cancel_return")

    @_serialized
    def sensor_override(self, *, mission_id, clock_id, compact=False, **command):
        identity = self._identity()
        if (not isinstance(mission_id, str) or not isinstance(clock_id, str)
                or identity is None or identity[:2] != (mission_id, clock_id)):
            raise RuntimeError("Sensor command mission or clock is stale")
        if self._runtime.state not in (RuntimeState.RUNNING, RuntimeState.PAUSED):
            raise RuntimeError("Sensor overrides require a running or paused mission")
        receipt = self._sensor_controls.queue(**command, timestamp_ns=identity[-1], relative_ns=self._relative_time())
        return {**self._status("sensor_override", compact=compact), "sensor_action": receipt}

    @_serialized
    def sensor_action_history(self):
        return {"mission": deepcopy(self._visible["mission"]), "history_version": self._sensor_controls.history_version,
                "actions": self._sensor_controls.history()}

    @_serialized
    def status(self, *, compact=False):
        return self._status(compact=compact)

    @_serialized
    def published_video(self):
        """Return the published run and decision alongside its decoded frame references."""
        if self._visible["current"] is None:
            return None, None, ()
        return self._runtime.mission, self._visible["last_timestamp_ns"], self._visible_video

    @_serialized
    def project_published(self, projector):
        """Project the visible decision without copying or consulting staged evidence."""
        current = self._published_current()
        if current is None:
            return None
        return projector(current)
