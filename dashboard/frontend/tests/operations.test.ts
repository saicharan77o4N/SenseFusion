import assert from 'node:assert/strict';
import test from 'node:test';
import { formatMissionClock, missionTimestamp, playbackAction, playbackProgress, spatialVerdictBadge } from '../src/missionControls.ts';
import { parseSpatial } from '../src/spatial.ts';
import { enterVisualization, exitVisualization } from '../src/fullscreen.ts';
import { beginStartup, observeStartup } from '../src/startup.ts';
import { conditionInference, evidenceState, estimateText, missionConditions, nodesFor, recoveryStages } from '../src/intelligence.ts';
import type { Visualization } from '../src/api.ts';

test('IGNITE conditions distinguish unconfigured inputs and do not infer fire from smoke', () => {
  const visual = { mission_id: 'ignite_hybrid_0001',
    fusion: ['gas_co', 'smoke', 'fire', 'distress', 'person', 'thermal_hazard'].map(task => ({ task })),
    missing: [{ kind: 'inferred', key: 'human_presence' }, { kind: 'inferred', key: 'combustion_environment' }],
  } as Visualization;
  assert.deepEqual(missionConditions(visual).relevant.map(row => row.task), ['person', 'fire', 'smoke', 'thermal_hazard']);
  assert.deepEqual(missionConditions(visual).other.map(row => row.task), ['gas_co', 'distress']);
  assert.equal(conditionInference(visual, 'fire'), undefined);
  assert.equal(conditionInference(visual, 'person')?.key, 'human_presence');
  assert.equal(missionConditions({ ...visual, mission_id: 'other' }).relevant.length, 6);
});

test('assessment time keeps exact epoch arithmetic and presents mission-relative milliseconds', () => {
  assert.equal(missionTimestamp('1700000014000123456', 1_700_000_000_000_000_000n), '00:14.000');
  assert.equal(missionTimestamp('75000000000'), '01:15.000');
});

test('one playback action follows the shared runtime state', () => {
  assert.deepEqual(['idle', 'running', 'paused', 'completed', 'failed'].map(
    state => playbackAction(state as Parameters<typeof playbackAction>[0], true).label),
  ['Play', 'Pause', 'Resume', 'Replay', 'Play']);
  assert.equal(playbackAction('completed', false).action, 'start');
});

test('fullscreen uses native when it engages and falls back when denied', async () => {
  let native = false;
  assert.equal(await enterVisualization(async () => { native = true; }, () => native), 'native');
  assert.equal(await enterVisualization(async () => { throw new Error('denied'); }, () => false), 'maximized');
  assert.equal(await enterVisualization(() => new Promise(() => {}), () => false, 15), 'maximized');
  assert.equal(await enterVisualization(null, () => false), 'maximized');
  let exit = 0, restore = 0;
  exitVisualization(true, async () => { exit++; }, () => restore++);
  exitVisualization(false, async () => { exit++; }, () => restore++);
  assert.equal(exit, 1);
  assert.equal(restore, 1);
});

test('startup follows a reconciled ticket until ready without resubmitting the command', async () => {
  const loading = { id: 'test', state: 'loading' as const, stage: 'Checking streams', elapsed_ms: 30001, error: null };
  const ready = { ...loading, stage: 'Mission ready', state: 'ready' as const };
  let posts = 0, reads = 0;
  const transport = { begin: async () => { posts++; throw new Error('reply lost'); },
    status: async () => (++reads === 1 ? loading : ready) };
  const first = await beginStartup(transport, { action: 'start', mission: 'demo' }, 'test', null);
  const phases: string[] = [];
  const result = await observeStartup(transport.status, first, state => { if (state) phases.push(state.state); }, async () => {});
  assert.deepEqual(phases, ['loading', 'ready']);
  assert.equal(result, ready);
  assert.equal(posts, 1);
});

const sensor: Visualization['sensors'][number] = {
  modality: 'rgb', health: 'healthy', availability: 'healthy', freshness: 'healthy', recovery: 'recovering',
  source: 'recorded', source_timestamp_ns: '100', sensor_id: 'rgb', age_seconds: 0, reasons: [],
  reliability: .4, recovery_factor: .4, eligibility: 'eligible', delivery: null,
};
const row: Visualization['fusion'][number] = {
  task: 'person', support: null, coverage: .25, contributions: [], reasons: ['rgb:eligible_coverage'],
  disagreement: [], uncertainty: [],
};
const contribution: Visualization['fusion'][number]['contributions'][number] = {
  modality: 'rgb', detector: 'person', sensor_id: 'rgb', polarity: 'positive', cached: false,
  eligible: true, weight: .4, reliability: .6, confidence: .7, timestamp: '100', reasons: [],
};

test('fusion distinguishes missing, explicit zero and retained support', () => {
  assert.equal(evidenceState(row, false), 'Insufficient evidence');
  assert.equal(nodesFor(row, [sensor])[0].state, 'No contribution');
  const negative = { ...row, support: 0, contributions: [{ ...contribution, polarity: 'negative' }] };
  assert.equal(evidenceState(negative, false), 'Supported negative');
  assert.equal(evidenceState({ ...row, support: .4, contributions: [{ ...contribution, cached: true }] }, false), 'Historical support');
  assert.equal(nodesFor({ ...row, contributions: [contribution] }, [sensor])[0].state, 'Contributing');
});

test('reconstruction preserves zero and recovery requires the published gate', () => {
  const estimate: Visualization['missing'][number] = {
    category: 'reconstructions', key: 'co_ppm', kind: 'inferred', units: 'ppm', method: 'bounded_hold',
    value: 0, interval: [0, 2], confidence: .3, source_timestamp_ns: '100', sources: [], provenance: [],
    reasons: [], uncertainty: [],
  };
  assert.equal(estimateText(estimate), '0.00 ppm');
  assert.equal(estimateText({ ...estimate, kind: 'unknown', value: null }), 'Estimate withheld');
  assert.equal(recoveryStages(sensor, null).at(-1)?.value, 'Awaiting eligibility');
  const restored = recoveryStages({ ...sensor, recovery: 'restored', recovery_factor: 1 }, null);
  assert.equal(restored.at(-1)?.value, 'Eligible');
  assert.equal(restored[3].value, 'Unavailable for this run');
});

test('dock progress and clock omit fake duration when duration is unavailable', () => {
  assert.equal(playbackProgress('5000000000', null, 'running'), null);
  assert.equal(playbackProgress('5000000000', '0', 'running'), null);
  assert.equal(playbackProgress(null, '10000000000', 'idle'), null);
  assert.equal(playbackProgress('2500000000', '10000000000', 'running'), 0.25);
  assert.equal(playbackProgress('9000000000', '10000000000', 'completed'), 1);
  assert.deepEqual(formatMissionClock('2500000000', null, true), { elapsed: '2.500 s', total: null });
  assert.deepEqual(formatMissionClock('2500000000', '10000000000', true), { elapsed: '2.500 s', total: '10.000 s' });
  assert.deepEqual(formatMissionClock('2500000000', '10000000000', false), { elapsed: '—', total: null });
});

test('spatial verdict badge distinguishes awaiting, rejected, unknown, blocked and clear states', () => {
  const ref = { frame: 'lidar_segment_0', origin: 'lidar_origin', segment: 0 };
  const now = '1583836591182590977';
  const base = { reference: ref, trajectory: [], coverage: null, zones: [], scenario: null, scan: null };
  assert.equal(spatialVerdictBadge(null, true).label, 'Return pending');
  assert.equal(spatialVerdictBadge(null, false).label, 'Awaiting');
  assert.equal(spatialVerdictBadge(parseSpatial({ ...base, routes: [] }, now), false).label, 'Assessed');
  assert.equal(spatialVerdictBadge(parseSpatial({ ...base, routes: [{ name: 'original', kind: 'rejected',
    status: 'unknown', points: [], truncated: false, distance: null, reasons: ['current_uncertainty_unacceptable'] }] }, now), false).label, 'Rejected');
  assert.equal(spatialVerdictBadge(parseSpatial({ ...base, routes: [{ name: 'original', kind: 'complete_candidate',
    status: 'unknown', points: [[0, 0, 0]], truncated: false, distance: null, reasons: [] }] }, now), false).label, 'Unknown');
  assert.equal(spatialVerdictBadge(parseSpatial({ ...base, routes: [{ name: 'original', kind: 'complete_candidate',
    status: 'blocked', points: [[0, 0, 0]], truncated: false, distance: 4, reasons: [] }] }, now), false).label, 'Blocked');
  assert.equal(spatialVerdictBadge(parseSpatial({ ...base, routes: [{ name: 'original', kind: 'complete_candidate',
    status: 'provisionally_clear', points: [[0, 0, 0]], truncated: false, distance: 4, reasons: [] }] }, now), false).label, 'Provisionally clear');
});
