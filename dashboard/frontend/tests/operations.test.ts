import assert from 'node:assert/strict';
import test from 'node:test';
import { playbackAction } from '../src/missionControls.ts';
import { enterVisualization, exitVisualization } from '../src/fullscreen.ts';
import { beginStartup, observeStartup } from '../src/startup.ts';
import { evidenceState, estimateText, nodesFor, recoveryStages } from '../src/intelligence.ts';
import type { Visualization } from '../src/api.ts';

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
