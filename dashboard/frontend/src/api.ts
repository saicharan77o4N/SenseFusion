import { parseNavigation, parseSpatial } from './spatial.ts';

const states = ['idle', 'running', 'paused', 'stopped', 'completed', 'failed'] as const;
const modes = ['synthetic', 'recorded_perception', 'recorded_navigation', 'hybrid'] as const;
const speeds = [0.5, 1, 2, 4] as const;

export type Speed = (typeof speeds)[number] | null;
export type State = (typeof states)[number];
const igniteModes = ['interactive', 'automated'] as const;
export type IgniteMode = (typeof igniteModes)[number];
export type SensorOperation = 'disable' | 'restore' | 'disable_all' | 'restore_all';
export type SensorCommand = { action: 'sensor_override'; command_id: string; mission_id: string; clock_id: string;
  expected_revision: number; operation: SensorOperation; sensors?: Modality[] };
export type Command =
  | { action: 'start'; mission: string; paused?: boolean; ignite_mode?: IgniteMode }
  | { action: 'restart'; paused?: boolean }
  | { action: 'seek'; clock_id: string; target_ns: string }
  | { action: 'set_speed'; speed: Speed }
  | { action: 'assess'; force?: boolean }
  | SensorCommand
  | { action: 'pause' | 'resume' | 'step' | 'stop' | 'poll' | 'request_return' | 'cancel_return' };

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
    duration_ns: nullableNanos(r.duration_ns ?? null, 'duration_ns'),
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
    assessment_count: count(p.assessment_count ?? 0, 'assessment count'),
    assessment_wall_ns: nanos(p.assessment_wall_ns ?? '0', 'assessment wall time'),
    sensor_controls: p.sensor_controls == null ? null : parseSensorControls(p.sensor_controls),
    sensor_action: p.sensor_action == null ? null : parseSensorAction(p.sensor_action),
  };
}

function parseAssessment(value: unknown) {
  const a = versioned(value, 'assessment');
  object(a.data, 'assessment data');
  if (a.assessment_status !== 'current_tick_only') invalid('assessment_status');
  const identity = mission(a.mission);
  const timestamp = nanos(a.timestamp_ns, 'assessment timestamp_ns');
  return {
    mission: identity,
    timestamp_ns: timestamp,
    assessment_revision: count(a.assessment_revision, 'assessment revision'),
    incidents: a.visual_incidents == null ? null : parseIncidents(a.visual_incidents, identity, timestamp),
    spatial: parseSpatial(a.visual_spatial, timestamp),
  };
}

const cameraStates = ['current', 'cached', 'stale', 'unavailable', 'blackout'] as const;
export type CameraName = 'rgb' | 'thermal';

function dimension(value: unknown, field: string) {
  const number = count(value, field);
  return number > 0 ? number : invalid(field);
}

function parseOverlays(value: unknown) {
  if (value == null) return [];
  if (!Array.isArray(value) || value.length > 2) invalid('overlay models');
  return list(value, entry => {
    const row = object(entry, 'overlay');
    const state = choice(row.state, ['observed', 'stale', 'unavailable'] as const, 'overlay state');
    const model = choice(row.model, ['person', 'fire', 'thermal'] as const, 'overlay model');
    if (!Array.isArray(row.boxes) || row.boxes.length > 64 || (state !== 'observed' && row.boxes.length))
      invalid('overlay boxes');
    const boxes = list(row.boxes, entry => {
      const box = object(entry, 'box');
      const bounds = box.bounds;
      if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite)
          || bounds[0] >= bounds[2] || bounds[1] >= bounds[3]) invalid('box bounds');
      const confidence = box.confidence;
      if (model === 'thermal' ? confidence !== null :
        typeof confidence !== 'number' || !Number.isFinite(confidence) || confidence < 0 || confidence > 1)
        invalid('box confidence');
      return { label: string(box.label, 'box label'), bounds: bounds as [number, number, number, number],
        confidence: confidence as number | null };
    }, 'boxes');
    return { model, state, boxes };
  }, 'overlays');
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
    overlays: parseOverlays(f.overlays),
  };
}

function parseFeed(value: unknown, decision: string, name: CameraName) {
  const f = object(value, 'camera feed');
  const status = choice(f.status, cameraStates, 'camera status');
  const frame = f.frame === null ? null : parseFrame(f.frame);
  const display = status === 'current' || status === 'cached';
  if (display !== Boolean(frame?.token) ||
      (display && (!frame?.display_width || !frame.display_height)) ||
      (frame && BigInt(frame.aligned_timestamp_ns) > BigInt(decision))) invalid('camera frame eligibility');
  if (frame?.overlays.some(group => (group.model === 'thermal') !== (name === 'thermal') || !display))
    invalid('camera overlay source');
  return { status, frame };
}

function parseCameras(value: unknown) {
  const c = object(value, 'cameras');
  const stamp = nanos(c.decision_timestamp_ns, 'camera decision_timestamp_ns');
  const feeds = object(c.feeds, 'camera feeds');
  const rgb = parseFeed(feeds.rgb, stamp, 'rgb');
  const history = c.ignite_rgb_overlays == null ? null : object(c.ignite_rgb_overlays, 'IGNITE RGB overlays');
  if (history && (c.historical || rgb.frame?.sensor_id !== 'ignite_rgb')) invalid('IGNITE RGB overlay source');
  return { ...mission(c), decision_timestamp_ns: stamp,
    ...(c.historical === undefined ? {} : { historical: bool(c.historical, 'historical cameras') }),
    refresh_after_ns: nullableNanos(c.refresh_after_ns, 'camera refresh_after_ns'),
    feeds: { rgb, thermal: parseFeed(feeds.thermal, stamp, 'thermal') },
    ...(history && { ignite_rgb_overlays: {
      width: dimension(history.width, 'IGNITE RGB overlay width'),
      height: dimension(history.height, 'IGNITE RGB overlay height'),
      samples: bounded(history.samples, 12, 'IGNITE RGB overlay samples', entry => {
        const row = object(entry, 'IGNITE RGB overlay sample');
        const source = nanos(row.source_timestamp_ns, 'IGNITE RGB overlay source time');
        if (BigInt(source) > BigInt(stamp)) invalid('future IGNITE RGB overlay');
        const [{boxes}] = parseOverlays([{model: 'fire', state: 'observed', boxes: row.boxes}]);
        if (boxes.some(box => box.label !== 'fire' && box.label !== 'smoke')) invalid('IGNITE RGB overlay class');
        return { source_timestamp_ns: source, sourceTime: Number(source) / 1e9, boxes };
      }),
    } }),
  };
}

export type CameraFeed = ReturnType<typeof parseFeed>;
export type IgniteRgbOverlayHistory = ReturnType<typeof parseCameras>['ignite_rgb_overlays'];

export function cameraUrl(name: CameraName, feed: CameraFeed | null) {
  const token = feed?.frame?.token;
  return token && (feed.status === 'current' || feed.status === 'cached')
    ? `/api/camera/${name}?frame=${token}` : null;
}

export const modalities = ['rgb', 'thermal', 'audio', 'gas', 'temperature', 'gps', 'lidar', 'imu'] as const;
export type Modality = (typeof modalities)[number];
const sensorOperations = ['disable', 'restore', 'disable_all', 'restore_all'] as const;
const applicationStates = ['pending', 'applied', 'superseded', 'no_change', 'not_applied'] as const;

function sensorList(value: unknown) {
  const rows = bounded(value, modalities.length, 'control sensors', entry => choice(entry, modalities, 'control sensor'));
  if (new Set(rows).size !== rows.length) invalid('duplicate control sensors');
  return rows;
}

function parseSensorControls(value: unknown) {
  const c = object(value, 'sensor controls');
  const supported = sensorList(c.supported);
  const requested = sensorList(c.requested);
  const effective = sensorList(c.effective);
  const scheduled: Partial<Record<Modality, string>> = {};
  for (const [key, value] of Object.entries(object(c.scheduled, 'scheduled faults'))) {
    const modality = choice(key, modalities, 'scheduled sensor');
    scheduled[modality] = string(value, 'scheduled mode');
  }
  if ([...requested, ...effective].some(m => !supported.includes(m))) invalid('unsupported override');
  return { supported, requested, effective, scheduled,
    revision: count(c.revision, 'control revision'), history_version: count(c.history_version, 'history version') };
}

function parseSensorAction(value: unknown) {
  const a = object(value, 'sensor action');
  const status = choice(a.status, applicationStates, 'application status');
  const effective = nullableNanos(a.effective_timestamp_ns, 'effective timestamp');
  const accepted = nullableNanos(a.accepted_timestamp_ns, 'accepted timestamp');
  const effectiveRelative = nullableNanos(a.effective_relative_ns, 'effective relative time');
  const acceptedRelative = nullableNanos(a.accepted_relative_ns, 'accepted relative time');
  if ((status === 'applied') !== (effective !== null) || (effective === null) !== (effectiveRelative === null) ||
      (accepted === null) !== (acceptedRelative === null) ||
      (accepted !== null && effective !== null && BigInt(effective) <= BigInt(accepted))) invalid('action timing');
  return { command_id: string(a.command_id, 'command id'), revision: count(a.revision, 'action revision'),
    operation: choice(a.operation, sensorOperations, 'operation'), sensors: sensorList(a.sensors),
    changed_sensors: sensorList(a.changed_sensors), superseded_sensors: sensorList(a.superseded_sensors),
    status, accepted_relative_ns: acceptedRelative, effective_relative_ns: effectiveRelative };
}

export type SensorAction = ReturnType<typeof parseSensorAction>;

export function parseSensorHistory(value: unknown) {
  const h = object(value, 'sensor action history');
  return { mission: h.mission === null ? null : mission(h.mission),
    history_version: count(h.history_version, 'history version'),
    actions: bounded(h.actions, 32, 'sensor actions', parseSensorAction) };
}
const healthStates = ['healthy', 'degraded', 'stale', 'unavailable', 'invalid', 'failed', 'recovering', 'unknown'] as const;
const kinds = ['observed', 'inferred', 'unknown'] as const;
const finite = (value: unknown, field: string) =>
  typeof value === 'number' && Number.isFinite(value) ? value : invalid(field);
const optionalNumber = (value: unknown, field: string) => value === null ? null : finite(value, field);
const optionalText = (value: unknown, field: string) => value === null ? null : string(value, field);

function bounded<T>(value: unknown, size: number, field: string, parse: (entry: unknown) => T) {
  if (!Array.isArray(value) || value.length > size) invalid(field);
  return list(value, parse, field);
}

function provenance(value: unknown) {
  const fields = Object.entries(object(value, 'provenance'));
  if (fields.length > 8) invalid('provenance capacity');
  return fields.map(([key, value]) => [key, string(value, 'provenance value')] as const);
}

const reasons = (value: unknown) => bounded(value, 6, 'reasons', entry => string(entry, 'reason'));

function sourceTime(value: unknown, now: string) {
  const timestamp = nullableNanos(value, 'source timestamp');
  if (timestamp !== null && BigInt(timestamp) > BigInt(now)) invalid('future source timestamp');
  return timestamp;
}

function parseIncidents(value: unknown, identity: ReturnType<typeof mission>, now: string) {
  const report = object(value, 'incidents');
  const rows = bounded(report.rows, 24, 'incident rows', entry => {
    const i = object(entry, 'incident');
    const l = i.location === null ? null : object(i.location, 'location');
    let location = null;
    if (l) {
      const ref = object(l.reference, 'spatial reference');
      const spatialMission = mission(ref.mission);
      const position = bounded(l.position_m, 3, 'position', entry => finite(entry, 'position coordinate'));
      if (position.length !== 3 || spatialMission.clock_id !== identity.clock_id ||
        spatialMission.mission_id !== identity.mission_id) invalid('incident location compatibility');
      location = { position, coordinate_frame: string(ref.coordinate_frame, 'position frame'),
        position_origin: string(ref.position_origin, 'position origin'),
        segment: ref.segment === null ? null : count(ref.segment, 'segment'),
        timestamp: sourceTime(l.timestamp_ns, now), uncertainty: finite(l.uncertainty_m, 'position uncertainty'),
        method: string(l.method, 'position method'), provenance: string(l.provenance, 'position provenance') };
    }
    const first = sourceTime(i.first_seen_ns, now);
    const last = sourceTime(i.last_seen_ns, now);
    if (first !== null && (last === null || BigInt(first) > BigInt(last))) invalid('incident freshness');
    const kind = choice(i.information_kind, kinds, 'information kind');
    if (location && kind !== 'observed') invalid('incident spatial evidence kind');
    const points = object(i.priority_components ?? {}, 'priority components');
    return { id: string(i.id, 'incident id'), eventId: optionalText(i.event_id ?? null, 'event id'),
      eventTime: sourceTime(i.event_timestamp_ns ?? null, now),
      track: i.track_id === null ? null : count(i.track_id, 'track id'),
      kind: string(i.kind, 'event kind'), semantic: string(i.semantic, 'semantic'),
      severity: string(i.severity, 'severity'), state: choice(i.state, ['active', 'stale', 'resolved', 'unknown'] as const, 'track state'),
      information_kind: kind, evidence_status: string(i.evidence_status, 'evidence status'),
      last_seen_ns: last, first_seen_ns: first, reliability: optionalNumber(i.reliability, 'incident reliability'),
      priority: optionalNumber(i.priority, 'priority'), review: bool(i.review, 'operator review'), location,
      priorityComponents: ['event_type', 'severity', 'freshness', 'reliability'].flatMap(key =>
        points[key] === undefined ? [] : [[key, finite(points[key], 'priority component')] as const]),
      evidenceWeight: optionalNumber(i.evidence_weight ?? null, 'evidence weight'),
      localization_reason: string(i.localization_reason, 'localization reason'),
      reasons: reasons(i.reasons), uncertainty: reasons(i.uncertainty),
      evidence: bounded(i.evidence, 6, 'incident evidence', entry => {
        const e = object(entry, 'evidence source');
        return { sensor_id: string(e.sensor_id, 'evidence sensor'), detector: string(e.detector, 'evidence detector'),
          evidenceId: optionalText(e.evidence_id ?? null, 'evidence id'),
          measurementId: optionalText(e.measurement_id ?? null, 'measurement id'),
          modality: string(e.modality, 'evidence modality'), timestamp: sourceTime(e.source_timestamp_ns, now),
          cached: bool(e.cached, 'cached'), confidence: optionalNumber(e.confidence, 'confidence'),
          provenance: provenance(e.provenance) };
      }) };
  });
  const total = count(report.total, 'total incidents');
  if (total < rows.length) invalid('incident total');
  return { total, rows };
}

export function parseVisualization(value: unknown) {
  const v = versioned(value, 'visualization');
  const now = nanos(v.decision_timestamp_ns, 'visualization timestamp');
  function stamp(value: unknown) {
    return sourceTime(value, now);
  }
  const sensors = bounded(v.sensors, modalities.length, 'sensors', entry => {
    const s = object(entry, 'sensor');
    return { modality: choice(s.modality, modalities, 'modality'), sensor_id: optionalText(s.sensor_id, 'sensor id'),
      availability: choice(s.availability, healthStates, 'availability'), health: choice(s.health, healthStates, 'health'),
      freshness: choice(s.freshness, healthStates, 'freshness'), delivery: optionalText(s.delivery, 'delivery'),
      source: choice(s.source ?? 'unavailable', ['recorded', 'simulated', 'unavailable'] as const, 'sensor source'),
      reliability: optionalNumber(s.reliability, 'reliability'), recovery_factor: optionalNumber(s.recovery_factor, 'recovery factor'),
      eligibility: optionalText(s.eligibility, 'eligibility'), recovery: optionalText(s.recovery, 'recovery'),
      source_timestamp_ns: stamp(s.source_timestamp_ns), age_seconds: optionalNumber(s.age_seconds, 'age'),
      reasons: bounded(s.reasons, 6, 'health reasons', item => string(item, 'reason')) };
  });
  if (sensors.length !== modalities.length || new Set(sensors.map(row => row.modality)).size !== modalities.length)
    invalid('sensor catalog');
  const measurements = bounded(v.measurements, 24, 'measurements', entry => {
    const m = object(entry, 'measurement');
    const kind = choice(m.kind, kinds, 'measurement kind');
    const value = optionalNumber(m.value, 'measurement value');
    const timestamp = stamp(m.source_timestamp_ns);
    if ((kind === 'unknown') !== (value === null) || (kind === 'observed' && timestamp === null))
      invalid('measurement evidence');
    return { key: string(m.key, 'metric'), modality: choice(m.modality, modalities, 'measurement modality'),
      value, units: string(m.units, 'units'), kind, state: string(m.state, 'measurement state'),
      source_timestamp_ns: timestamp, provenance: provenance(m.provenance) };
  });
  if (new Set(measurements.map(row => row.key)).size !== measurements.length) invalid('duplicate metrics');
  const fusion = bounded(v.fusion ?? [], 16, 'fusion', entry => {
    const row = object(entry, 'fusion assessment');
    return { task: string(row.task, 'fusion task'), support: optionalNumber(row.support, 'support'),
      coverage: optionalNumber(row.coverage, 'coverage'), disagreement: reasons(row.disagreement),
      reasons: reasons(row.reasons), uncertainty: reasons(row.uncertainty),
      contributions: bounded(row.contributions, 20, 'fusion contributions', entry => {
        const item = object(entry, 'contribution');
        return { modality: string(item.modality, 'contribution modality'), detector: string(item.detector, 'detector'),
          sensor_id: string(item.sensor_id, 'contribution source'), polarity: string(item.polarity, 'polarity'),
          cached: bool(item.cached, 'cached'), eligible: bool(item.eligible, 'eligibility'),
          weight: optionalNumber(item.weight, 'weight'), reliability: optionalNumber(item.reliability, 'source reliability'),
          confidence: optionalNumber(item.confidence, 'model confidence'), timestamp: stamp(item.source_timestamp_ns),
          reasons: reasons(item.reasons) };
      }) };
  });
  const missing = bounded(v.missing ?? [], 24, 'missing estimates', entry => {
    const row = object(entry, 'missing estimate');
    const interval = row.interval === null ? null : bounded(row.interval, 2, 'interval', entry => finite(entry, 'interval bound'));
    if (interval && (interval.length !== 2 || interval[0] > interval[1])) invalid('interval bounds');
    const kind = choice(row.kind, kinds, 'estimate kind');
    const value = optionalNumber(row.value, 'estimate value');
    if (kind === 'unknown' && value !== null) invalid('unknown estimate value');
    return { key: string(row.key, 'estimate key'), kind, value, units: optionalText(row.units, 'estimate units'),
      category: choice(row.category, ['inferences', 'reconstructions'] as const, 'estimate category'),
      method: optionalText(row.method, 'estimate method'), interval, confidence: optionalNumber(row.confidence, 'estimate confidence'),
      source_timestamp_ns: stamp(row.source_timestamp_ns), provenance: provenance(row.provenance),
      reasons: reasons(row.reasons), uncertainty: reasons(row.uncertainty),
      sources: bounded(row.sources, 6, 'estimate sources', entry => {
        const source = object(entry, 'estimate source');
        return { sensor_id: string(source.sensor_id, 'estimate source id'), timestamp: stamp(source.source_timestamp_ns),
          detector: optionalText(source.detector, 'estimate detector'), reliability: optionalNumber(source.reliability, 'estimate reliability') };
      }) };
  });
  const execution = v.return_execution == null ? null : object(v.return_execution, 'return execution');
  const executionPoints = (value: unknown) => bounded(value ?? [], 1024, 'execution path', entry => {
    const coordinates = bounded(entry, 3, 'execution point', item => finite(item, 'execution coordinate'));
    return coordinates.length === 3 ? coordinates as [number, number, number] : invalid('execution point');
  });
  const motion = v.image_motion == null ? null : object(v.image_motion, 'image motion');
  const journey = v.reference_journey == null ? null : object(v.reference_journey, 'reference journey');
  const cache = v.inference_cache_hits == null ? null : object(v.inference_cache_hits, 'inference cache');
  return { ...mission(v), decision_timestamp_ns: now, mode: choice(v.mode, modes, 'visualization mode'),
    sensors, measurements, fusion, missing, recalibration: optionalText(v.recalibration ?? null, 'recalibration'),
    navigation: parseNavigation(v.navigation, now),
    inferenceCacheHits: cache && { person: count(cache.person, 'person cache hits'), fire: count(cache.fire, 'fire cache hits') },
    imageMotion: motion && { state: choice(motion.state, ['indeterminate', 'low_image_motion', 'image_motion'] as const, 'motion state'),
      inlierFraction: optionalNumber(motion.inlier_fraction, 'feature inlier fraction') },
    referenceJourney: journey && {
      state: choice(journey.state, ['exploration', 'playing', 'finished', 'cancelled'] as const, 'reference journey state'),
      position: executionPoints([journey.position])[0], outbound: executionPoints(journey.outbound), travelled: executionPoints(journey.travelled),
      heading: journey.heading == null ? null : executionPoints([journey.heading])[0],
      length: finite(journey.length_m, 'reference journey length'), remaining: optionalNumber(journey.remaining_m, 'reference distance'),
      eta: optionalNumber(journey.remaining_seconds, 'reference remaining time'),
    },
    return_verdict: v.return_verdict == null ? null : choice(v.return_verdict, ['no_eligible_route', 'eligible'] as const, 'return verdict'),
    observationEvents: bounded(v.observation_events ?? [], 96, 'observation events', entry => {
      const row = object(entry, 'observation event');
      const timestamp = stamp(row.timestamp_ns);
      return { id: string(row.id, 'observation ID'), kind: string(row.kind, 'observation type'),
        timestamp, sensor: string(row.sensor, 'observation sensor'), detector: string(row.detector, 'observation detector'),
        confidence: optionalNumber(row.confidence, 'observation confidence'),
        measurement: optionalText(row.measurement, 'observation measurement') };
    }),
    returnExecution: execution && {
      state: choice(execution.state, ['idle', 'accepted', 'executing', 'suspended', 'cancelled', 'completed', 'rejected'] as const, 'execution state'),
      reason: optionalText(execution.reason, 'execution reason'),
      remaining: optionalNumber(execution.remaining_m, 'remaining distance'),
      remainingSeconds: optionalNumber(execution.remaining_seconds ?? null, 'estimated seconds remaining'),
      reference: execution.reference == null ? null : (() => {
        const fields = bounded(execution.reference, 3, 'return reference', entry => entry);
        if (fields.length !== 3) return invalid('return reference');
        return { frame: string(fields[0], 'return frame'), origin: string(fields[1], 'return origin'),
          segment: fields[2] === null ? null : count(fields[2], 'return segment') };
      })(),
      path: executionPoints(execution.path), outbound: executionPoints(execution.outbound),
      travelled: executionPoints(execution.travelled),
    } };
}

export type Visualization = ReturnType<typeof parseVisualization>;

export function parseSnapshot(value: unknown) {
  const s = object(value, 'snapshot');
  const playback = s.playback === null ? null : parsePlayback(s.playback);
  const selected = s.selected === null ? null : string(s.selected, 'selected');
  if ((selected === null) !== (playback === null)) invalid('selected playback');
  const cameras = s.cameras == null ? null : parseCameras(s.cameras);
  const runtime = playback?.runtime;
  const visual = s.visualization == null ? null : parseVisualization(s.visualization);
  const retainTerminal = runtime?.state === 'completed' && (selected === 'ignite' || selected === 'return_validation');
  const visualCompatible = runtime && visual && (runtime.hasCurrent || retainTerminal) && runtime.mission?.mission_id === visual.mission_id &&
    runtime.mission?.clock_id === visual?.clock_id && runtime.last_timestamp_ns === visual?.decision_timestamp_ns;
  const compatible = (selected === 'fire' || selected === 'ignite' || selected?.startsWith('import_')) &&
    ((active(playback) && runtime?.hasCurrent) || (selected === 'ignite' && retainTerminal && cameras?.historical)) &&
    cameras?.mission_id === runtime?.mission?.mission_id && cameras?.clock_id === runtime?.mission?.clock_id &&
    (cameras?.decision_timestamp_ns === runtime?.last_timestamp_ns || !!(selected === 'ignite' && cameras?.historical &&
      runtime?.last_timestamp_ns && BigInt(cameras.decision_timestamp_ns) <= BigInt(runtime.last_timestamp_ns)));
  return {
    selected, playback,
    ...(s.ignite_mode == null ? {} : { igniteMode: choice(s.ignite_mode, igniteModes, 'IGNITE mode') }),
    ...(s.seek_reason === undefined ? {} : { seekReason: s.seek_reason === null ? null : string(s.seek_reason, 'seek reason') }),
    assessment: s.assessment === undefined || s.assessment === null ? null : parseAssessment(s.assessment),
    assessmentError: optionalText(s.assessment_error ?? null, 'assessment error'),
    cameras: compatible ? cameras : null,
    visualization: visualCompatible ? visual : null,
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

async function request(path: string, command?: Command, cameras = false, compact = true,
  extra: Record<string, string> = {}, timeout = 30_000): Promise<unknown> {
  const response = await fetch(path, {
    signal: AbortSignal.timeout(timeout),
    headers: { ...(compact && { 'X-SenseFusion-Telemetry': 'compact', 'X-SenseFusion-Visualization': '1' }),
      ...(command && { 'Content-Type': 'application/json', 'X-SenseFusion-Command': '1' }),
      ...(cameras && { 'X-SenseFusion-Cameras': '1' }), ...extra },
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

export function parseInspection(value: unknown) {
  const snapshot = parseSnapshot(value);
  const runtime = snapshot.playback?.runtime;
  if (!runtime?.hasCurrent) return null;
  const data = object(object(object(value, 'snapshot').playback, 'playback').runtime, 'runtime').current;
  return { mission: runtime.mission!, timestamp: runtime.last_timestamp_ns!, data: object(data, 'inspection evidence') };
}

export type StartCommand = Extract<Command, { action: 'start' | 'restart' | 'seek' }>;

export function parseInitialization(value: unknown) {
  const ticket = object(value, 'initialization response').initialization;
  if (ticket === null) return null;
  const r = object(ticket, 'initialization');
  return { id: string(r.id, 'initialization ID'),
    state: choice(r.state, ['loading', 'ready', 'failed'] as const, 'initialization state'),
    stage: string(r.stage, 'initialization stage'), elapsed_ms: count(r.elapsed_ms, 'initialization time'),
    error: optionalText(r.error, 'initialization error') };
}

export const initializationApi = {
  async status() { return parseInitialization(await request('/api/initialization', undefined, false, false, {}, 5000)); },
  async begin(job: StartCommand, id: string, clock: string | null) {
    return parseInitialization(await request('/api/command', job, false, false, {
      'X-SenseFusion-Initialization': id, ...(clock && { 'X-SenseFusion-Clock': clock }),
    }, 5000));
  },
};

export const api = {
  async importMission(name: string, file: File) {
    const response = await fetch('/api/import', { method: 'POST', body: file, headers: {
      'Content-Type': 'video/mp4', 'X-SenseFusion-Command': '1', 'X-SenseFusion-Mission-Name': encodeURIComponent(name),
    } });
    const body = object(await response.json(), 'import result');
    if (!response.ok) throw new Error(optionalText(body.error, 'import error') ?? 'Import failed');
    const result = object(body.mission, 'imported mission');
    return { id: string(result.id, 'mission ID'), duration: nanos(result.duration_ns, 'recording duration') };
  },
  async catalog() { return parseCatalog(await request('/api/missions')); },
  async status(cameras = false) { return parseSnapshot(await request('/api/status', undefined, cameras)); },
  async command(command: Command, cameras = false) { return parseSnapshot(await request('/api/command', command, cameras)); },
  async inspect() { return parseInspection(await request('/api/status', undefined, false, false)); },
  async sensorHistory() { return parseSensorHistory(await request('/api/sensor-actions')); },
  async incidentPage(report: Assessment, offset: number) {
    const params = new URLSearchParams({ clock_id: report.mission.clock_id, timestamp: report.timestamp_ns,
      revision: String(report.assessment_revision), offset: String(offset) });
    return parseIncidents(await request('/api/incident-page?' + params), report.mission, report.timestamp_ns);
  },
};
