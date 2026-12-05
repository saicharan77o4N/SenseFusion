import assert from 'node:assert/strict';
import test from 'node:test';
import { allIncidents, historical, presentIncidents } from '../src/incidents.ts';
import type { IncidentView } from '../src/incidents.ts';

function row(id: string, priority: number, updates: Partial<IncidentView> = {}): IncidentView {
  return { id, eventId: 'event-' + id, eventTime: '100', track: null, kind: 'fire', semantic: 'fire',
    severity: 'high', state: 'active', information_kind: 'observed', evidence_status: 'detector_supported',
    last_seen_ns: '100', first_seen_ns: null, reliability: .5, priority, review: false, location: null,
    localization_reason: 'no range', reasons: [], uncertainty: [], priorityComponents: [], evidenceWeight: 1,
    evidence: [{ evidenceId: 'evidence-' + id, measurementId: 'reading-' + id, sensor_id: 'camera', detector: 'fire',
      modality: 'rgb', timestamp: '100', cached: false, confidence: .5, provenance: [] }], ...updates };
}

test('grouping preserves evidence and identities with deterministic priority order', () => {
  const fire = row('b', 60);
  const duplicate = row('a', 60);
  const older = row('c', 99, { state: 'resolved' });
  const person = row('person', 78, { kind: 'person' });
  const rows = [fire, duplicate, older, person];
  const result = presentIncidents(rows, allIncidents, true, true);
  assert.deepEqual(result.groups.map(group => group.members.map(row => row.id)), [['person'], ['a', 'b'], ['c']]);
  assert.equal(result.groups[1].members[1], fire);
  assert.equal(result.groups[1].members[1].evidence[0].evidenceId, 'evidence-b');
  assert.equal(presentIncidents(rows, allIncidents, true, false).groups.length, 4);
  assert.deepEqual(rows.map(row => row.id), ['b', 'a', 'c', 'person']);
});

test('type, severity, lifecycle and information filters combine without grouping localized reports', () => {
  const local = row('local', 30, { location: { coordinate_frame: 'lidar', position_origin: 'lidar_origin',
    timestamp: '100', segment: 1, position: [0, 0, 0], uncertainty: .2, method: 'range_bearing', provenance: 'test' } });
  const inferred = row('inferred', 29, { information_kind: 'inferred' });
  const stale = row('stale', 19, { state: 'stale' });
  const rows = [local, row('unlocalized', 5), inferred, stale];
  assert.equal(presentIncidents(rows, allIncidents, true, true).groups.length, 4);
  const filters = { kind: 'fire', severity: 'high', state: 'stale', information: 'historical' };
  assert.equal(presentIncidents(rows, filters, true, true).groups[0].members[0], stale);
  assert.equal(presentIncidents(rows, { ...allIncidents, information: 'inferred' }, true, true).count, 1);
  assert.equal(presentIncidents(rows, { ...allIncidents, information: 'historical' }, false, true).count, 4);
  assert.equal(historical(local, true), false);
});
