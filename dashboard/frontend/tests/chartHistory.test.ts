import assert from 'node:assert/strict';
import test from 'node:test';
import { modalities, parseVisualization } from '../src/api.ts';
import { addPoint, MAX_POINTS } from '../src/chartHistory.ts';
import type { History } from '../src/chartHistory.ts';

const epoch = 1583836591182590977n;
export function visualWire(time: bigint, clock = 'a', value: number | null = 0) {
  return { schema_version: 1, mission_id: 'fire', clock_id: clock, decision_timestamp_ns: String(time),
    mode: 'recorded_perception',
    sensors: modalities.map(modality => ({ modality, sensor_id: null, availability: 'unknown', health: 'unknown',
      freshness: 'unknown', delivery: null, reliability: null, recovery_factor: null, eligibility: null,
      recovery: null, source_timestamp_ns: null, age_seconds: null, reasons: [] })),
    measurements: [{ key: 'co_ppm', modality: 'gas', value, units: 'ppm',
      kind: value === null ? 'unknown' : 'observed', state: value === null ? 'unavailable' : 'current',
      source_timestamp_ns: String(time), provenance: {} }] };
}

test('chart retains gaps, exact timestamps and zero, bounds history and resets for a fresh clock', () => {
  let history: History | null = null;
  for (let i = 0; i <= MAX_POINTS; i++) {
    const elapsed = BigInt(i) * 300_000_000n;
    history = addPoint(history, parseVisualization(visualWire(epoch + elapsed)), String(elapsed));
  }
  assert.equal(history!.points.length, MAX_POINTS);
  const before = history!.points.at(-1)!;
  assert.equal(before.readings.co_ppm.value, 0);
  const next = BigInt(before.timestamp) + 1n;
  history = addPoint(history, parseVisualization(visualWire(next, 'a', null)), '72000000001');
  assert.equal(history.points.at(-1)?.timestamp, String(next));
  assert.deepEqual(history.points.at(-1)?.readings, {});
  history = addPoint(history, parseVisualization(visualWire(epoch, 'b')), '0');
  assert.equal(history.points.length, 1);
});

test('compact payload rejects missing sensors and future measurement timestamps', () => {
  const wire = visualWire(epoch);
  assert.throws(() => parseVisualization({ ...wire, sensors: [] }), /catalog/);
  wire.measurements[0].source_timestamp_ns = String(epoch + 1n);
  assert.throws(() => parseVisualization(wire), /future/);
});
