import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { api, cameraUrl, currentAssessment, duration, parseSensorHistory, parseSnapshot, pollDelay, RejectedCommand } from '../src/api.ts';
import type { Command, Snapshot, State } from '../src/api.ts';
import { PlaybackSession } from '../src/playback.ts';

const EPOCH = '1583836591182590977';
const CLOCK = { mission_id: 'demo', clock_id: 'run-one' };
const IDLE = parseSnapshot({ selected: null, playback: null });
const noActions = async () => ({ mission: null, history_version: 0, actions: [] });

const faultCommand = { action: 'sensor_override', command_id: 'fault-1', ...CLOCK,
  expected_revision: 0, operation: 'disable', sensors: ['rgb'] } as const;

function faultWire(accepted = false) {
  const snapshot = wire('paused', EPOCH);
  const receipt = { command_id: 'fault-1', revision: 1, status: 'pending', operation: 'disable',
    sensors: ['rgb'], changed_sensors: ['rgb'], superseded_sensors: [], accepted_timestamp_ns: EPOCH,
    accepted_relative_ns: '0', effective_timestamp_ns: null, effective_relative_ns: null };
  return { ...snapshot, playback: { ...snapshot.playback,
    sensor_controls: { supported: ['rgb'], requested: accepted ? ['rgb'] : [], effective: [], scheduled: {},
      revision: Number(accepted), history_version: Number(accepted) }, sensor_action: accepted ? receipt : null } };
}

test('sensor command feedback follows the server receipt while published evidence stays current', async () => {
  let resolveCommand: (value: Snapshot) => void = () => {};
  const { session } = fixture(() => new Promise(resolve => { resolveCommand = resolve; }),
    async () => parseSnapshot(faultWire()));
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ ...faultCommand, sensors: ['rgb'] });
  assert.equal(session.snapshot().sensorFeedback?.state, 'pending');
  assert.deepEqual(session.snapshot().playback?.sensor_controls?.requested, []);
  resolveCommand(parseSnapshot(faultWire(true)));
  await setImmediate();
  assert.equal(session.snapshot().sensorFeedback?.state, 'success');
  assert.deepEqual(session.snapshot().playback?.sensor_controls?.requested, ['rgb']);
  assert.deepEqual(session.snapshot().playback?.sensor_controls?.effective, []);
  assert.equal(session.snapshot().playback?.runtime.last_timestamp_ns, EPOCH);
  close();
});

test('media visibility only changes presentation requests and retains the shared chart history', async () => {
  const snap = wire('paused', EPOCH);
  const calibration = { schema_version: 1, ...CLOCK, mode: 'synthetic', decision_timestamp_ns: EPOCH,
    sensors: ['rgb', 'thermal', 'audio', 'gas', 'temperature', 'gps', 'lidar', 'imu'].map(modality => ({
      modality, sensor_id: null, availability: 'unknown', health: 'unknown', freshness: 'unknown', delivery: null,
      reliability: null, recovery_factor: null, eligibility: null, recovery: null,
      source_timestamp_ns: null, age_seconds: null, reasons: [],
    })), measurements: [] };
  const reads: string[] = [];
  const { session, pending } = fixture(async command => {
    reads.push(command.action);
    return parseSnapshot(snap);
  }, async () => parseSnapshot({ ...snap, visualization: calibration }));
  const close = session.subscribe(() => {});
  await setImmediate();
  const history = session.snapshot().chartHistory;
  assert.equal(history?.points.length, 1);
  session.setMediaVisible(false);
  session.setMediaVisible(true);
  await setImmediate();
  assert.equal(session.snapshot().chartHistory, history);
  assert.equal(session.snapshot().playback?.runtime.last_timestamp_ns, EPOCH);
  assert.deepEqual(reads, []);
  assert.equal(pending.size, 0);
  close();
});

test('lost sensor replies reconcile against history, while rejected commands show an error', async () => {
  const record = faultWire(true).playback.sensor_action;
  let attempt = 0;
  const { session } = fixture(async () => {
    if (++attempt === 1) throw new Error('lost reply');
    throw new RejectedCommand('Stale sensor control revision');
  }, async () => parseSnapshot(faultWire(attempt > 0)), undefined,
  async () => parseSensorHistory({ mission: CLOCK, history_version: 1, actions: [record] }));
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ ...faultCommand, sensors: ['rgb'] });
  await setImmediate();
  assert.equal(session.snapshot().sensorFeedback?.state, 'success');
  assert.deepEqual(session.snapshot().playback?.sensor_controls?.requested, ['rgb']);
  session.send({ ...faultCommand, command_id: 'stale', sensors: ['rgb'] });
  await setImmediate();
  assert.equal(session.snapshot().sensorFeedback?.state, 'error');
  assert.match(session.snapshot().sensorFeedback?.message ?? '', /Stale/);
  close();
});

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

const FRAME_TOKEN = '12'.repeat(16);

function cameraWire(status = 'current', state: State = 'paused') {
  const video = wire(state, EPOCH);
  return { ...video, selected: 'fire', cameras: {
    ...CLOCK, decision_timestamp_ns: EPOCH, refresh_after_ns: null as string | null, feeds: {
      rgb: { status, frame: { token: ['current', 'cached'].includes(status) ? FRAME_TOKEN : null,
        sensor_id: 'rgb', source_timestamp_ns: '100000001', source_timestamp_seconds: .100000001,
        aligned_timestamp_ns: EPOCH, content_revision: '', frame_index: 3, original_width: 1920,
        original_height: 1080, display_width: 640, display_height: 360 } },
      thermal: { status: 'unavailable', frame: null },
    },
  } };
}

test('camera JPEG URLs require validated current or cached footage from the published decision', () => {
  for (const status of ['current', 'cached', 'stale', 'blackout', 'unavailable']) {
    const snapshot = parseSnapshot(cameraWire(status));
    assert.equal(snapshot.cameras?.feeds.rgb.status, status);
    assert.equal(snapshot.cameras?.feeds.rgb.frame?.source_timestamp_ns, '100000001');
    assert.equal(cameraUrl('rgb', snapshot.cameras?.feeds.rgb ?? null),
      ['current', 'cached'].includes(status) ? `/api/camera/rgb?frame=${FRAME_TOKEN}` : null);
    assert.equal(cameraUrl('thermal', snapshot.cameras?.feeds.thermal ?? null), null);
  }
  for (const fields of [{ clock_id: 'old-run' }, { mission_id: 'other' },
    { decision_timestamp_ns: String(BigInt(EPOCH) + 1n) }]) {
    const video = cameraWire();
    assert.equal(parseSnapshot({ ...video, cameras: { ...video.cameras, ...fields } }).cameras, null);
  }
  assert.equal(parseSnapshot({ ...cameraWire(), selected: 'navigation' }).cameras, null);
  assert.equal(parseSnapshot(cameraWire('current', 'stopped')).cameras, null);
});

test('bad or future frame metadata fails validation and transport loss clears footage', async () => {
  const video = cameraWire();
  video.cameras.feeds.rgb.frame.aligned_timestamp_ns = String(BigInt(EPOCH) + 1n);
  assert.throws(() => parseSnapshot(video), /eligibility/);
  video.cameras.feeds.rgb.frame.token = '../../other.jpg';
  assert.throws(() => parseSnapshot(video), /camera token/);
  const { session } = fixture(async ({ action }) => {
    if (action === 'start') return parseSnapshot(cameraWire());
    throw new Error('lost reply');
  });
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'fire', paused: true });
  await setImmediate();
  assert.ok(session.snapshot().cameras);
  session.send({ action: 'step' });
  await setImmediate();
  assert.equal(session.snapshot().cameras, null);
  close();
});

test('overlay payload cannot migrate to another camera or unavailable frame', () => {
  const overlay = { model: 'fire', state: 'observed', boxes: [{ label: 'smoke', confidence: .8, bounds: [10, 20, 30, 40] }] };
  const valid = cameraWire();
  const frame = { ...valid.cameras.feeds.rgb.frame, overlays: [overlay] };
  valid.cameras.feeds.rgb.frame = frame;
  assert.equal(parseSnapshot(valid).cameras?.feeds.rgb.frame?.overlays[0].boxes[0].label, 'smoke');
  assert.throws(() => parseSnapshot({ ...valid, cameras: { ...valid.cameras, feeds: {
    ...valid.cameras.feeds, thermal: { status: 'current', frame },
  } } }), /overlay source/);
  assert.throws(() => parseSnapshot({ ...valid, cameras: { ...valid.cameras, feeds: {
    ...valid.cameras.feeds, rgb: { status: 'stale', frame: { ...frame, token: null } },
  } } }), /overlay source/);
});

test('an imported RGB mission retains only current-clock camera metadata', () => {
  const wire = { ...cameraWire(), selected: 'import_' + 'a'.repeat(32) };
  assert.ok(parseSnapshot(wire).cameras?.feeds.rgb.frame);
  assert.equal(parseSnapshot({ ...wire, cameras: { ...wire.cameras, clock_id: 'other' } }).cameras, null);
});

test('a paused presentation refresh uses read-only status without advancing the decision', async () => {
  let reads = 0;
  const commands: string[] = [];
  const { session, pending, fire } = fixture(async ({ action }) => {
    commands.push(action);
    const reply = cameraWire('cached');
    reply.cameras.refresh_after_ns = '190000001';
    return parseSnapshot(reply);
  }, async () => ++reads === 1 ? IDLE : parseSnapshot(cameraWire()));
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'step' });
  await setImmediate();
  assert.equal([...pending.values()][0].ms, 191);
  fire();
  await setImmediate();
  assert.deepEqual(commands, ['step']);
  assert.equal(reads, 2);
  assert.equal(session.snapshot().cameras?.feeds.rgb.status, 'current');
  assert.equal(session.snapshot().playback?.runtime.last_timestamp_ns, EPOCH);
  assert.equal(pending.size, 0);
  close();
});

test('native preview leaves JPEG encoding opt-out through startup and playback', async () => {
  const requests: (boolean | undefined)[] = [];
  const session = new PlaybackSession({
    catalog: async () => [],
    inspect: async () => null,
    sensorHistory: noActions,
    status: async (jpeg) => { requests.push(jpeg); return IDLE; },
    command: async (_command, jpeg) => {
      requests.push(jpeg);
      return parseSnapshot(cameraWire());
    },
  });
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'fire', paused: true });
  await setImmediate();
  assert.deepEqual(requests, [false, false]);
  assert.equal(session.snapshot().cameras, null);
  close();
});

function fixture(command: (command: Command) => Promise<Snapshot>, status = async () => IDLE,
  inspect: typeof api.inspect = async () => null, sensorHistory: typeof api.sensorHistory = noActions) {
  let id = 0;
  const pending = new Map<number, { callback: () => void; ms: number }>();
  const timers = {
    set(callback: () => void, ms: number) { pending.set(++id, { callback, ms }); return id; },
    clear(timer: number) { pending.delete(timer); },
  };
  const session = new PlaybackSession({ catalog: async () => [], status, command, inspect, sensorHistory }, timers);
  session.setEvidenceVideo(true);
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

test('historical incidents are retained only as a separate same-clock assessment', async () => {
  const base = wire('paused', EPOCH);
  const last = String(BigInt(EPOCH) - 1n);
  const next = String(BigInt(EPOCH) + 1n);
  const item = { id: 'track:1', track_id: 1, kind: 'fire', semantic: 'fire', severity: 'critical', state: 'stale',
    information_kind: 'observed', evidence_status: 'detector_supported', first_seen_ns: last, last_seen_ns: last,
    reliability: .8, priority: 20, review: true, location: null, localization_reason: 'unlocalized',
    evidence: [{ sensor_id: 'rgb', detector: 'fire', modality: 'rgb', source_timestamp_ns: last,
      cached: true, confidence: .8, provenance: { model: 'FireWatch' } }], reasons: [], uncertainty: [] };
  const visual_incidents = { total: 1, rows: [item] };
  const { session } = fixture(async ({ action }) => {
    if (action === 'assess') return parseSnapshot({ ...base, assessment: { ...report(), visual_incidents } });
    if (action === 'step') return parseSnapshot(wire('paused', next));
    if (action === 'restart') return parseSnapshot(wire('paused', next, { ...CLOCK, clock_id: 'new' }));
    return parseSnapshot(base);
  });
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo', paused: true });
  await setImmediate();
  session.send({ action: 'assess' });
  await setImmediate();
  assert.equal(session.snapshot().assessment?.incidents?.rows[0].state, 'stale');
  assert.deepEqual(session.snapshot().incidentReport?.incidents?.rows[0].evidence[0].provenance, [['model', 'FireWatch']]);
  session.send({ action: 'step' });
  await setImmediate();
  assert.equal(session.snapshot().assessment, null);
  assert.equal(session.snapshot().incidentReport?.timestamp_ns, EPOCH);
  session.send({ action: 'restart', paused: true });
  await setImmediate();
  assert.equal(session.snapshot().incidentReport, null);
  assert.throws(() => parseSnapshot({ ...base, assessment: { ...report(), visual_incidents:
    { total: 1, rows: [{ ...item, last_seen_ns: next }] } } }), /future/);
  close();
});

test('inspection accepts only the paused published decision and clears on step', async () => {
  const next = String(BigInt(EPOCH) + 1n);
  let timestamp = next;
  const { session } = fixture(async ({ action }) => parseSnapshot(wire('paused', action === 'step' ? next : EPOCH)),
    async () => IDLE, async () => ({ mission: CLOCK, timestamp, data: { evidence: 'published' } }));
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo', paused: true });
  await setImmediate();
  session.send({ action: 'inspect' });
  await setImmediate();
  assert.equal(session.snapshot().inspection, null);
  timestamp = EPOCH;
  session.send({ action: 'inspect' });
  await setImmediate();
  assert.equal(session.snapshot().inspection?.data.evidence, 'published');
  session.send({ action: 'step' });
  await setImmediate();
  assert.equal(session.snapshot().inspection, null);
  close();
});

test('return controls and a newer tick suppress earlier spatial assessment eligibility', async () => {
  const next = String(BigInt(EPOCH) + 1n);
  const latest = wire('paused', EPOCH);
  const pending = wire('paused', EPOCH);
  pending.playback.runtime.pending_return_control = 'request';
  const assess = { ...report(), visual_spatial: { reference: null, scan: null, coverage: null,
    routes: [], zones: [], trajectory: [], scenario: null } };
  const { session } = fixture(async ({ action }) => {
    if (action === 'assess') return parseSnapshot({ ...latest, assessment: assess });
    if (action === 'request_return') return parseSnapshot(pending);
    if (action === 'step') return parseSnapshot(wire('paused', next));
    return parseSnapshot(latest);
  });
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo', paused: true });
  await setImmediate();
  session.send({ action: 'assess' });
  await setImmediate();
  assert.ok(session.snapshot().assessment?.spatial);
  session.send({ action: 'request_return' });
  await setImmediate();
  assert.equal(session.snapshot().assessment, null);
  session.send({ action: 'step' });
  await setImmediate();
  assert.equal(session.snapshot().assessment, null);
  close();
});

test('manual assessment while paused reports progress, a returned failure and exact-decision success', async () => {
  const paused = wire('paused', EPOCH);
  let release!: (snapshot: Snapshot) => void;
  const { session } = fixture(async ({ action }) => action === 'assess'
    ? new Promise(resolve => { release = resolve; }) : parseSnapshot(paused));
  const close = session.subscribe(() => {});
  await setImmediate();
  session.send({ action: 'start', mission: 'demo', paused: true });
  await setImmediate();
  session.send({ action: 'assess', force: true });
  assert.equal(session.snapshot().assessmentFeedback?.state, 'pending');
  release(parseSnapshot({ ...paused, assessment_error: 'A staged decision is present.' }));
  await setImmediate();
  assert.equal(session.snapshot().assessmentFeedback?.state, 'error');
  assert.match(session.snapshot().assessmentFeedback!.message, /staged/);
  assert.equal(session.snapshot().playback?.runtime.last_timestamp_ns, EPOCH);
  session.send({ action: 'assess', force: true });
  release(parseSnapshot({ ...paused, assessment: { ...report(), assessment_revision: 10 } }));
  await setImmediate();
  assert.equal(session.snapshot().assessmentFeedback?.state, 'error');
  assert.equal(session.snapshot().assessment, null);
  session.send({ action: 'assess', force: true });
  release(parseSnapshot({ ...paused, assessment: report() }));
  await setImmediate();
  assert.equal(session.snapshot().assessmentFeedback?.state, 'success');
  assert.equal(session.snapshot().assessment?.timestamp_ns, EPOCH);
  assert.equal(session.snapshot().playback?.runtime.state, 'paused');
  close();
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
