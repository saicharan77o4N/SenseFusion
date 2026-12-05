"""Mission-clock scoped operator intent and bounded receipts for playback."""
from collections import deque
from copy import deepcopy
import re


SENSORS = ('rgb', 'thermal', 'audio', 'gas', 'temperature', 'gps', 'lidar', 'imu')
HISTORY_LIMIT = 32
_COMMAND_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')


class SensorControls:
    def __init__(self, supported):
        self.supported = tuple(m for m in SENSORS if m in supported)
        self.requested = self.effective = frozenset()
        self.revision = self.history_version = 0
        self._history = deque(maxlen=HISTORY_LIMIT)
        self._acquired = None

    def status(self, scheduled):
        return dict(supported=self.supported, requested=sorted(self.requested),
                    effective=sorted(self.effective), scheduled=scheduled,
                    revision=self.revision, history_version=self.history_version)

    def history(self):
        return [deepcopy(record) for record, _ in reversed(self._history)]

    def queue(self, *, command_id, expected_revision, operation, sensors, timestamp_ns, relative_ns):
        if not isinstance(command_id, str) or not _COMMAND_ID.fullmatch(command_id):
            raise ValueError('Invalid sensor command ID')
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError('Expected a nonnegative sensor control revision')
        if operation not in ('disable', 'restore', 'disable_all', 'restore_all'):
            raise ValueError('Unknown sensor operation')
        bulk = operation.endswith('_all')
        if bulk:
            if sensors is not None:
                raise ValueError('Bulk actions use all supported sensors')
            targets = frozenset(self.supported)
        else:
            if (not isinstance(sensors, list) or not 1 <= len(sensors) <= len(SENSORS)
                    or any(not isinstance(m, str) or m not in SENSORS for m in sensors)
                    or len(set(sensors)) != len(sensors)):
                raise ValueError('Expected a nonempty list of unique sensor modalities')
            targets = frozenset(sensors)
        if not targets or not targets.issubset(self.supported):
            raise ValueError('Sensor is absent or unsupported for this mission')
        fingerprint = expected_revision, operation, targets
        for record, previous in self._history:
            if record['command_id'] == command_id:
                if previous != fingerprint:
                    raise RuntimeError('Sensor command ID was used with different parameters')
                return deepcopy(record)
        if expected_revision != self.revision:
            raise RuntimeError('Stale sensor control revision. Refresh status before sending a new command')

        updated = self.requested | targets if operation.startswith('disable') else self.requested - targets
        changed = self.requested ^ updated
        acquired_revision = 0 if self._acquired is None else self._acquired[0]
        for record, _ in self._history:
            if record['status'] != 'pending' or record['revision'] <= acquired_revision:
                continue
            superseded = set(record['superseded_sensors']) | (changed & set(record['changed_sensors']))
            record['superseded_sensors'] = sorted(superseded)
            if superseded == set(record['changed_sensors']):
                record['status'] = 'superseded'
        self.requested = updated
        self.revision += 1
        self.history_version += 1
        record = dict(command_id=command_id, revision=self.revision, operation=operation,
                      sensors=sorted(targets), changed_sensors=sorted(changed), superseded_sensors=[],
                      status='pending' if changed else 'no_change', accepted_timestamp_ns=timestamp_ns,
                      accepted_relative_ns=relative_ns, effective_timestamp_ns=None, effective_relative_ns=None)
        self._history.append((record, fingerprint))
        return deepcopy(record)

    def acquire(self, apply):
        if self.requested != self.effective:
            apply(self.requested)
        self._acquired = self.revision, self.requested

    def publish(self, timestamp_ns, relative_ns):
        revision, self.effective = self._acquired
        self._acquired = None
        for record, _ in self._history:
            if record['status'] == 'pending' and record['revision'] <= revision:
                record.update(status='applied', effective_timestamp_ns=timestamp_ns,
                              effective_relative_ns=relative_ns)
                self.history_version += 1

    def finish(self):
        self._acquired = None
        for record, _ in self._history:
            if record['status'] == 'pending':
                record['status'] = 'not_applied'
                self.history_version += 1
