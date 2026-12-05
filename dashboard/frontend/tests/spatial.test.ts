import assert from 'node:assert/strict';
import test from 'node:test';
import { appendPose, collectScans, cloudWithheldReason, historySegments, mayKeepScan, parseNavigation, parseSpatial,
  routePresentation } from '../src/spatial.ts';

test('display accumulation is bounded and drops incompatible or sensor-local geometry', () => {
  let history: ReturnType<typeof collectScans> = null;
  for (let i = 0; i < 8; i++) {
    const time = String(BigInt(i) * 500_000_000n);
    const nav = parseNavigation(pose(time), time)!;
    const result = collectScans(history, 'a', time, nav, { reference: ref, local: false, time,
      sensor: 'lidar', total: 1024, points: Array.from({ length: 1024 }, () => [1, 2, 3]), id: String(i) });
    assert.ok(result);
    assert.ok(result.scans.length <= 4);
    assert.ok(result.scans.reduce((sum, scan) => sum + scan.points.length, 0) <= 2048);
    history = result;
  }
  const time = '4000000000';
  const nav = parseNavigation(pose(time), time)!;
  assert.equal(collectScans(history, 'new', time, nav, null)?.scans.length, 0);
  assert.equal(collectScans(history, 'a', time, { ...nav, continuity: false }, null)?.scans.length, 0);
  assert.equal(collectScans(history, 'a', time, { ...nav, orientation: null }, null), null);
  assert.equal(collectScans(history, 'a', time, { ...nav, scanAvailable: false }, null), null);
  assert.equal(collectScans(history, 'new', time, nav, { reference: { ...ref, segment: null }, local: true,
    time, sensor: 'lidar', total: 1, points: [[0, 1, 2]], id: 'local' })?.scans.length, 0);
  const late = '8000000000';
  assert.equal(collectScans(history, 'a', late, parseNavigation(pose(late), late)!, null)?.scans.length, 0);
});
import type { SpatialHistory, Vec3 } from '../src/spatial.ts';

const ref = { frame: 'lidar_segment_0', origin: 'lidar_origin', segment: 0 };
const now = '1583836591182590977';
const pose = (timestamp: string, continuity = true, frame = ref) => ({
  reference: frame, position: [1, 2, 3], position_timestamp_ns: timestamp,
  position_kind: 'measurement_derived', orientation: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  orientation_available: true, orientation_frame: frame.frame, continuity, position_uncertainty_m: .1,
  orientation_uncertainty_rad: .03, mode: 'lidar_only', sources: ['lidar'], gps_status: 'healthy',
  return_requested: false, return_trigger: null, scan_available: true,
});

test('map history preserves epoch nanoseconds, breaks links at outages and resets on a clock change', () => {
  const start = BigInt(now);
  let history: SpatialHistory | null = null;
  for (let n = 0; n < 362; n++) {
    const at = String(start + BigInt(n));
    history = appendPose(history, 'clock', at, parseNavigation(pose(at), at));
  }
  assert.equal(history?.samples.length, 360);
  assert.equal(history?.samples[0].timestamp, String(start + 2n));
  const at = String(start + 362n);
  history = appendPose(history, 'clock', at, parseNavigation({
    ...pose(at), position: null, position_timestamp_ns: null, reference: null, orientation: null,
  }, at));
  const restored = String(start + 363n);
  history = appendPose(history, 'clock', restored, parseNavigation(pose(restored), restored));
  assert.equal(history?.samples.at(-1)?.previous, false);
  assert.equal(historySegments(history, { ...ref, segment: 1 }).length, 0);
  history = appendPose(history, 'new clock', now, parseNavigation(pose(now, false), now));
  assert.equal(history?.samples.length, 1);
});

test('stale positions cannot orient the marker and a foreign or expired cloud cannot persist', () => {
  const future = String(BigInt(now) + 1n);
  assert.throws(() => parseNavigation(pose(now), future), /pose binding/);
  const nav = parseNavigation(pose(now), now)!;
  assert.equal(mayKeepScan(now, now, nav, { ...ref, origin: 'gps' }, false), false);
  assert.equal(mayKeepScan(now, String(BigInt(now) + 1_200_000_001n), nav, ref, false), false);
  assert.equal(mayKeepScan(now, now, { ...nav, scanAvailable: false }, ref, false), false);
});

test('compact assessment rejects oversized, future and mismatched scan geometry', () => {
  const scene = { reference: ref, trajectory: [], routes: [], coverage: null, zones: [], scenario: null,
    scan: { reference: ref, sensor_local: false, timestamp_ns: now, sensor_id: 'lidar',
      scan_id: 'scan:1', total: 1001, points: [[1, 2, 3] as Vec3] } };
  assert.deepEqual(parseSpatial(scene, now)?.cloud?.points, [[1, 2, 3]]);
  assert.throws(() => parseSpatial({ ...scene, scan: { ...scene.scan,
    points: Array.from({ length: 1025 }, () => [1, 2, 3]) } }, now), /capacity/);
  assert.throws(() => parseSpatial({ ...scene, scan: { ...scene.scan,
    timestamp_ns: String(BigInt(now) + 1n) } }, now), /future/);
  assert.throws(() => parseSpatial({ ...scene, scan: { ...scene.scan,
    reference: { ...ref, segment: 1 } } }, now), /scan binding/);
});

test('route verdicts and spatial withholding reasons remain distinct', () => {
  const wire = { reference: ref, trajectory: [], coverage: null, zones: [], scenario: null, scan: null };
  const route = { name: 'original', kind: 'rejected', status: 'unknown', points: [], truncated: false,
    distance: null, reasons: ['current_uncertainty_unacceptable'] };
  assert.match(routePresentation(null, false).summary, /Awaiting/);
  assert.match(routePresentation(parseSpatial({ ...wire, routes: [route] }, now), false).summary, /rejected/);
  for (const status of ['unknown', 'blocked']) {
    const tested = parseSpatial({ ...wire, routes: [{ ...route, kind: 'complete_candidate', status, points: [[1, 2, 3]] }],
      alternative: { status: 'no_supported_alternative', reasons: [] } }, now);
    assert.match(routePresentation(tested, false).summary, new RegExp(status));
    assert.equal(routePresentation(tested, false).alternative, 'No supported alternative');
  }
  const nav = parseNavigation({ ...pose(now), orientation: null, orientation_available: false,
    orientation_frame: null, orientation_withheld_reason: 'uncertainty_limit' }, now)!;
  const cloud = parseSpatial({ ...wire, routes: [], scan: {
    reference: { frame: 'os1_lidar', origin: 'lidar_origin', segment: null }, sensor_local: true,
    timestamp_ns: now, sensor_id: 'lidar', scan_id: 'scan', points: [[1, 2, 3]], total: 1,
  } }, now)?.cloud;
  assert.match(cloudWithheldReason(nav, cloud, true, true)!, /uncertainty limit.*Sensor-local scan/);
});
