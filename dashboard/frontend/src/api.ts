const states = ['idle', 'running', 'paused', 'stopped', 'completed', 'failed'] as const;
const modes = ['synthetic', 'recorded_perception', 'recorded_navigation'] as const;
const speeds = [0.5, 1, 2, 4] as const;

export type Speed = (typeof speeds)[number] | null;
export type State = (typeof states)[number];
export type Command =
  | { action: 'start'; mission: string; paused?: boolean }
  | { action: 'restart'; paused?: boolean }
  | { action: 'set_speed'; speed: Speed }
  | { action: 'assess'; force?: boolean }
  | { action: 'pause' | 'resume' | 'step' | 'stop' | 'poll' };

function invalid(field: string): never {
  throw new Error(`Invalid dashboard payload (${field})`);
}

function object(value: unknown, field: string): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : invalid(field);
}

function string(value: unknown, field: string): string {
  return typeof value === 'string' && value.length > 0 ? value : invalid(field);
}

function bool(value: unknown, field: string): boolean {
  return typeof value === 'boolean' ? value : invalid(field);
}

function count(value: unknown, field: string): number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : invalid(field);
}

function choice<T>(value: unknown, options: readonly T[], field: string): T {
  const match = options.find(option => option === value);
  return match === undefined ? invalid(field) : match;
}

function list<T>(value: unknown, parse: (entry: unknown) => T, field: string): T[] {
  return Array.isArray(value) ? value.map(parse) : invalid(field);
}

function nanos(value: unknown, field: string): string {
  return typeof value === 'string' && /^(0|[1-9][0-9]*)$/.test(value) && value.length <= 32
    ? value : invalid(field);
}

function nullableNanos(value: unknown, field: string): string | null {
  return value === null ? value : nanos(value, field);
}

function versioned(value: unknown, field: string) {
  const valueObject = object(value, field);
  if (valueObject.schema_version !== 1) invalid(`${field}.schema_version`);
  return valueObject;
}

function mission(value: unknown) {
  const m = object(value, 'mission');
  return { mission_id: string(m.mission_id, 'mission_id'), clock_id: string(m.clock_id, 'clock_id') };
}

export function parseCatalog(value: unknown) {
  return list(object(value, 'catalog').missions, entry => {
    const m = object(entry, 'catalog mission');
    return { id: string(m.id, 'id'), label: string(m.label, 'label'),
      mode: choice(m.mode, modes, 'mode'), return_controls: bool(m.return_controls, 'return_controls') };
  }, 'missions');
}

function parseRuntime(value: unknown) {
  const r = versioned(value, 'runtime');
  const state = choice(r.state, states, 'state');
  const identity = r.mission === null ? null : mission(r.mission);
  const timestamp = nullableNanos(r.last_timestamp_ns, 'last_timestamp_ns');
  const hasCurrent = r.current !== null;
  if ((state === 'running' || state === 'paused') && !identity) invalid('active mission identity');
  if (hasCurrent) {
    object(r.current, 'current');
    if (!identity || timestamp === null || (state !== 'running' && state !== 'paused')) invalid('current identity');
  }
  const pending = r.pending_return_control ?? null;
  const alignment = r.recording_alignment == null ? null : object(r.recording_alignment, 'recording alignment');
  const offset = alignment?.thermal_offset_seconds;
  return {
    state, mission: identity, last_timestamp_ns: timestamp, hasCurrent,
    elapsed_ns: nullableNanos(r.elapsed_ns, 'elapsed_ns'),
    time_basis: choice(r.time_basis, ['recorded_epoch_ns', 'mission_relative_ns'] as const, 'time_basis'),
    processed_ticks: count(r.processed_ticks, 'processed_ticks'),
    cleanup_uncertain: bool(r.cleanup_uncertain, 'cleanup_uncertain'),
    recording_alignment: alignment ? {
      thermal_offset_seconds: typeof offset === 'number' && Number.isFinite(offset) ? offset : invalid('thermal offset'),
      synchronization_status: choice(alignment.synchronization_status, ['estimated', 'uncertain', 'manual', 'disabled'] as const, 'synchronization status'),
    } : null,
    pending_return_control: pending === null ? null : choice(pending, ['request', 'cancel'] as const, 'pending_return_control'),
    errors: list(r.errors, entry => {
      const e = object(entry, 'runtime error');
      return { stage: string(e.stage, 'stage'), message: typeof e.message === 'string' ? e.message : invalid('message') };
    }, 'errors'),
  };
}

function parsePlayback(value: unknown) {
  const p = versioned(value, 'playback');
  const achieved = p.achieved_speed;
  return {
    runtime: parseRuntime(p.runtime),
    requested_speed: p.requested_speed === null ? null : choice(p.requested_speed, speeds, 'requested_speed'),
    achieved_speed: achieved === null || (typeof achieved === 'number' && Number.isFinite(achieved) && achieved >= 0)
      ? achieved : invalid('achieved_speed'),
    wait_ns: nanos(p.wait_ns, 'wait_ns'),
    last_release_lag_ns: nullableNanos(p.last_release_lag_ns, 'last_release_lag_ns'),
    assessment_due: bool(p.assessment_due, 'assessment_due'),
    assessment_revision: count(p.assessment_revision, 'assessment_revision'),
  };
}

function parseAssessment(value: unknown) {
  const a = versioned(value, 'assessment');
  object(a.data, 'assessment data');
  if (a.assessment_status !== 'current_tick_only') invalid('assessment_status');
  return {
    mission: mission(a.mission),
    timestamp_ns: nanos(a.timestamp_ns, 'assessment timestamp_ns'),
    assessment_revision: count(a.assessment_revision, 'assessment revision'),
  };
}

const cameraStates = ['current', 'cached', 'stale', 'unavailable', 'blackout'] as const;
export type CameraName = 'rgb' | 'thermal';

function dimension(value: unknown, field: string) {
  const number = count(value, field);
  return number > 0 ? number : invalid(field);
}

function parseFrame(value: unknown) {
  const f = object(value, 'camera frame');
  const token = f.token;
  const seconds = f.source_timestamp_seconds;
  return {
    token: token === null || (typeof token === 'string' && /^[a-f0-9]{32}$/.test(token)) ? token : invalid('camera token'),
    sensor_id: string(f.sensor_id, 'camera sensor_id'),
    frame_index: count(f.frame_index, 'frame_index'),
    source_timestamp_ns: nanos(f.source_timestamp_ns, 'camera source_timestamp_ns'),
    source_timestamp_seconds: typeof seconds === 'number' && Number.isFinite(seconds) && seconds >= 0 ? seconds : invalid('camera source time'),
    aligned_timestamp_ns: nanos(f.aligned_timestamp_ns, 'camera aligned_timestamp_ns'),
    content_revision: typeof f.content_revision === 'string' ? f.content_revision : invalid('content_revision'),
    original_width: dimension(f.original_width, 'original_width'),
    original_height: dimension(f.original_height, 'original_height'),
    display_width: f.display_width === null ? null : dimension(f.display_width, 'display_width'),
    display_height: f.display_height === null ? null : dimension(f.display_height, 'display_height'),
  };
}

function parseFeed(value: unknown, decision: string) {
  const f = object(value, 'camera feed');
  const status = choice(f.status, cameraStates, 'camera status');
  const frame = f.frame === null ? null : parseFrame(f.frame);
  const display = status === 'current' || status === 'cached';
  if (display !== Boolean(frame?.token) ||
      (display && (!frame?.display_width || !frame.display_height)) ||
      (frame && BigInt(frame.aligned_timestamp_ns) > BigInt(decision))) invalid('camera frame eligibility');
  return { status, frame };
}

function parseCameras(value: unknown) {
  const c = object(value, 'cameras');
  const stamp = nanos(c.decision_timestamp_ns, 'camera decision_timestamp_ns');
  const feeds = object(c.feeds, 'camera feeds');
  return { ...mission(c), decision_timestamp_ns: stamp,
    refresh_after_ns: nullableNanos(c.refresh_after_ns, 'camera refresh_after_ns'),
    feeds: { rgb: parseFeed(feeds.rgb, stamp), thermal: parseFeed(feeds.thermal, stamp) } };
}

export type CameraFeed = ReturnType<typeof parseFeed>;

export function cameraUrl(name: CameraName, feed: CameraFeed | null) {
  const token = feed?.frame?.token;
  return token && (feed.status === 'current' || feed.status === 'cached')
    ? `/api/camera/${name}?frame=${token}` : null;
}

export function parseSnapshot(value: unknown) {
  const s = object(value, 'snapshot');
  const playback = s.playback === null ? null : parsePlayback(s.playback);
  const selected = s.selected === null ? null : string(s.selected, 'selected');
  if ((selected === null) !== (playback === null)) invalid('selected playback');
  const cameras = s.cameras == null ? null : parseCameras(s.cameras);
  const runtime = playback?.runtime;
  const compatible = selected === 'fire' && active(playback) && runtime?.hasCurrent &&
    cameras?.mission_id === runtime.mission?.mission_id && cameras?.clock_id === runtime.mission?.clock_id &&
    cameras?.decision_timestamp_ns === runtime.last_timestamp_ns;
  return {
    selected, playback,
    assessment: s.assessment === undefined || s.assessment === null ? null : parseAssessment(s.assessment),
    cameras: compatible ? cameras : null,
  };
}

export type Mission = ReturnType<typeof parseCatalog>[number];
export type Snapshot = ReturnType<typeof parseSnapshot>;
export type Playback = ReturnType<typeof parsePlayback>;
export type Assessment = NonNullable<Snapshot['assessment']>;

export const active = (p: Playback | null) => p?.runtime.state === 'running' || p?.runtime.state === 'paused';

export function currentAssessment(report: Assessment | null, p: Playback | null) {
  return report && p && active(p) && p.runtime.hasCurrent && !p.runtime.pending_return_control &&
    report.mission.clock_id === p.runtime.mission?.clock_id &&
    report.mission.mission_id === p.runtime.mission.mission_id &&
    report.timestamp_ns === p.runtime.last_timestamp_ns &&
    report.assessment_revision === p.assessment_revision ? report : null;
}

export function duration(value: string | null | undefined) {
  if (value == null) return '—';
  const ns = BigInt(value);
  return `${ns / 1_000_000_000n}.${String(ns / 1_000_000n % 1_000n).padStart(3, '0')} s`;
}

export function pollDelay(wait: string) {
  const ms = (BigInt(wait) + 999_999n) / 1_000_000n;
  return Number(ms > 5n ? ms < 2_147_483_647n ? ms : 2_147_483_647n : 5n);
}

export class RejectedCommand extends Error {}

async function request(path: string, command?: Command, cameras = false): Promise<unknown> {
  const response = await fetch(path, {
    signal: AbortSignal.timeout(30_000),
    headers: { 'X-SenseFusion-Telemetry': 'compact', ...(command && { 'Content-Type': 'application/json', 'X-SenseFusion-Command': '1' }),
      ...(cameras && { 'X-SenseFusion-Cameras': '1' }) },
    ...(command && { method: 'POST',
      body: JSON.stringify(command) }),
  });
  const body: unknown = await response.json();
  if (!response.ok) {
    const detail = object(body, 'HTTP error').error;
    const message = typeof detail === 'string' ? detail : `HTTP ${response.status}`;
    if (command && response.status >= 400 && response.status < 500) throw new RejectedCommand(message);
    throw new Error(message);
  }
  return body;
}

export const api = {
  async catalog() { return parseCatalog(await request('/api/missions')); },
  async status(cameras = false) { return parseSnapshot(await request('/api/status', undefined, cameras)); },
  async command(command: Command, cameras = false) { return parseSnapshot(await request('/api/command', command, cameras)); },
};
