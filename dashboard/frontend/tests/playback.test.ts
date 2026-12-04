import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { currentAssessment, duration, parseSnapshot, pollDelay, RejectedCommand } from '../src/api.ts';
import type { Command, Snapshot, State } from '../src/api.ts';
import { PlaybackSession } from '../src/playback.ts';

const EPOCH = '1583836591182590977';
const CLOCK = { mission_id: 'demo', clock_id: 'run-one' };
const IDLE = parseSnapshot({ selected: null, playback: null });

function wire(state: State, timestamp: string | null = null, identity = CLOCK) {
  return {
    selected: 'demo',
    playback: { schema_version: 1, requested_speed: 1, achieved_speed: null, wait_ns: '15000001',
      last_release_lag_ns: '0', assessment_due: false, assessment_revision: 0,
      runtime: { schema_version: 1, state, mission: identity, last_timestamp_ns: timestamp,
        elapsed_ns: timestamp ? '0' : null, processed_ticks: timestamp ? 1 : 0,
        time_basis: 'recorded_epoch_ns', current: timestamp && ['running', 'paused'].includes(state) ? {} : null,
        cleanup_uncertain: false, errors: [], pending_return_control: null as string | null } },
  };
}

function report() {
  return { schema_version: 1, mission: CLOCK, timestamp_ns: EPOCH, assessment_revision: 0,
    assessment_status: 'current_tick_only', data: {} };
}

function fixture(command: (command: Command) => Promise<Snapshot>, status = async () => IDLE) {
  let id = 0;
  const pending = new Map<number, { callback: () => void; ms: number }>();
  const timers = {
    set(callback: () => void, ms: number) { pending.set(++id, { callback, ms }); return id; },
    clear(timer: number) { pending.delete(timer); },
  };
  const session = new PlaybackSession({ catalog: async () => [], status, command }, timers);
  return {
    session, pending,
    fire() {
      const [timer, job] = [...pending][0];
      pending.delete(timer);
      job.callback();
    },
  };
}

test('epoch nanoseconds remain exact and wait rounds up', () => {
  const next = String(BigInt(EPOCH) + 1n);
  const p = parseSnapshot(wire('running', EPOCH)).playback!;
  assert.equal(p.runtime.last_timestamp_ns, EPOCH);
  assert.notEqual(parseSnapshot(wire('running', next)).playback?.runtime.last_timestamp_ns, EPOCH);
  assert.equal(duration('12345678901'), '12.345 s');
  assert.equal(pollDelay(p.wait_ns), 16);
  assert.throws(() => parseSnapshot(wire('running', Number(EPOCH) as unknown as string)), /timestamp_ns/);
  assert.throws(() => parseSnapshot(wire('unexpected' as State)), /state/);
  const invalid = wire('running');
  assert.throws(() => parseSnapshot({ ...invalid, playback: { ...invalid.playback, schema_version: 2 } }), /schema_version/);
});

test('assessment requires exact mission, clock, timestamp and revision with live evidence', () => {
  const base = wire('paused', EPOCH);
  const snapshot = parseSnapshot({ ...base, assessment: report() });
  assert.ok(currentAssessment(snapshot.assessment, snapshot.playback));
  for (const incompatible of [
    { ...report(), mission: { ...CLOCK, mission_id: 'foreign' } },
    { ...report(), mission: { ...CLOCK, clock_id: 'old-clock' } },
    { ...report(), timestamp_ns: String(BigInt(EPOCH) + 1n) },
    { ...report(), assessment_revision: 1 },
  ]) {
    assert.equal(currentAssessment(parseSnapshot({ ...base, assessment: incompatible }).assessment, snapshot.playback), null);
  }
  base.playback.runtime.pending_return_control = 'cancel';
  assert.equal(currentAssessment(snapshot.assessment, parseSnapshot(base).playback), null);
  assert.equal(currentAssessment(snapshot.assessment, parseSnapshot(wire('completed', EPOCH)).playback), null);
});

test('remounts share one poll and a queued pause takes priority over an assessment', async () => {
  const operations: string[] = [];
  let release!: (snapshot: Snapshot) => void;
  let initialStatusReads = 0;
  const { session, pending, fire } = fixture(async ({ action }) => {
    operations.push(action);
    if (action === 'poll') return new Promise(resolve => { release = resolve; });
    return parseSnapshot(wire(action === 'pause' ? 'paused' : 'running', EPOCH));
  }, async () => { initialStatusReads++; return IDLE; });
  const unmount = session.subscribe(() => {});
  unmount();
  const unmountSecond = session.subscribe(() => {});
  await setImmediate();
  assert.equal(initialStatusReads, 1);
  session.send({ action: 'start', mission: 'demo' });
  await setImmediate();
  assert.equal(pending.size, 1);
  assert.equal([...pending.values()][0].ms, 16);
  fire();
  unmountSecond();
  const unmountThird = session.subscribe(() => {});
  assert.equal(pending.size, 0);
  session.send({ action: 'pause' });
  assert.deepEqual(operations, ['start', 'poll']);
  const tick = wire('running', EPOCH);
  tick.playback.assessment_due = true;
  release(parseSnapshot(tick));
  await setImmediate();
  assert.deepEqual(operations, ['start', 'poll', 'pause']);
  assert.equal(session.snapshot().playback?.runtime.state, 'paused');
  assert.equal(pending.size, 0);
  unmountThird();
});

test('single-step leaves playback paused and restart clears old-clock assessment', async () => {
  const { session, pending, fire } = fixture(async ({ action }) => {
    const reply = wire(action === 'stop' ? 'stopped' : 'paused',
      action === 'step' || action === 'assess' ? EPOCH : null,
      action === 'restart' ? { ...CLOCK, clock_id: 'run-two' } : CLOCK);
    reply.playback.assessment_due = action === 'step' || action === 'assess';
    return parseSnapshot({ ...reply, assessment: action === 'assess' || action === 'restart' ? report() : null });
  });
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo', paused: true });
  await setImmediate();
  session.send({ action: 'step' });
  await setImmediate();
  assert.equal(session.snapshot().playback?.runtime.state, 'paused');
  fire();
  await setImmediate();
  assert.ok(session.snapshot().assessment);
  assert.equal(pending.size, 0);
  session.send({ action: 'restart', paused: true });
  await setImmediate();
  assert.equal(session.snapshot().playback?.runtime.mission?.clock_id, 'run-two');
  assert.equal(session.snapshot().assessment, null);
  assert.equal(session.snapshot().playback?.runtime.hasCurrent, false);
  session.send({ action: 'stop' });
  await setImmediate();
  assert.equal(session.snapshot().playback?.runtime.state, 'stopped');
  assert.equal(pending.size, 0);
  close();
});

test('lost mutation reply reconciles by status and waits for operator approval to poll', async () => {
  let requests = 0;
  let reads = 0;
  const { session, pending } = fixture(async () => {
    requests++;
    throw new Error('Network interrupted');
  }, async () => ++reads === 1 ? IDLE : parseSnapshot(wire('running')));
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo' });
  await setImmediate();
  assert.equal(requests, 1);
  assert.equal(reads, 2);
  assert.equal(session.snapshot().suspended, true);
  assert.match(session.snapshot().message!, /outcome uncertain/);
  assert.equal(pending.size, 0);
  session.continuePolling();
  assert.equal(pending.size, 1);
  close();
});

test('failed reconciliation disconnects until a read-only reconnect succeeds', async () => {
  let reads = 0;
  const { session, pending } = fixture(async () => {
    throw new RejectedCommand('Invalid state');
  }, async () => {
    if (++reads === 2) throw new Error('Disconnected');
    return IDLE;
  });
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo' });
  await setImmediate();
  assert.equal(session.snapshot().connection, 'offline');
  assert.match(session.snapshot().message!, /Command rejected/);
  session.send({ action: 'connect' });
  await setImmediate();
  assert.equal(session.snapshot().connection, 'online');
  assert.equal(reads, 3);
  assert.equal(pending.size, 0);
  close();
});
