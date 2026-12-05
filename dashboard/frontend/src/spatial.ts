export type Vec3 = [number, number, number];
type Ref = { frame: string; origin: string; segment: number | null };
type Box = { id: string; minimum: Vec3; maximum: Vec3 };

function invalid(field: string): never { throw new Error(`Invalid spatial payload (${field})`); }
function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : invalid('object');
}
function string(value: unknown) { return typeof value === 'string' && value.length > 0 ? value : invalid('label'); }
function optionalText(value: unknown) { return value === null ? null : string(value); }
function number(value: unknown) { return typeof value === 'number' && Number.isFinite(value) ? value : invalid('number'); }
function optionalNumber(value: unknown) { return value === null ? null : number(value); }
function id(value: unknown) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : invalid('identifier');
}
function bool(value: unknown) { return typeof value === 'boolean' ? value : invalid('boolean'); }
function list<T>(value: unknown, maximum: number, parse: (value: unknown) => T): T[] {
  return Array.isArray(value) && value.length <= maximum ? value.map(parse) : invalid('array capacity');
}
function time(value: unknown, now: string) {
  const stamp = string(value);
  if (!/^(0|[1-9][0-9]{0,31})$/.test(stamp) || BigInt(stamp) > BigInt(now)) invalid('future or invalid timestamp');
  return stamp;
}
function vector(value: unknown): Vec3 {
  const row = list(value, 3, number);
  return row.length === 3 ? row as Vec3 : invalid('3D vector');
}
function ref(value: unknown): Ref {
  const row = object(value);
  return { frame: string(row.frame), origin: string(row.origin), segment: row.segment === null ? null : id(row.segment) };
}
export function sameFrame(a: Ref | null, b: Ref | null) {
  return !!a && !!b && a.frame === b.frame && a.origin === b.origin && a.segment === b.segment;
}

export function parseNavigation(value: unknown, now: string) {
  if (value == null) return null;
  const v = object(value);
  const reference = v.reference === null ? null : ref(v.reference);
  const position = v.position === null ? null : vector(v.position);
  const positionTimestamp = v.position_timestamp_ns === null ? null : time(v.position_timestamp_ns, now);
  const orientation = v.orientation === null ? null : list(v.orientation, 3, vector);
  const orientationAvailable = bool(v.orientation_available);
  const orientationFrame = optionalText(v.orientation_frame);
  if (Boolean(reference) !== Boolean(position) || Boolean(positionTimestamp) !== Boolean(position) ||
      (orientation && (orientation.length !== 3 || positionTimestamp !== now ||
        !orientationAvailable || reference?.frame !== orientationFrame))) invalid('pose binding');
  return { reference, position, positionTimestamp, positionKind: string(v.position_kind),
    orientation, orientationAvailable, orientationFrame, continuity: bool(v.continuity),
    orientationWithheldReason: optionalText(v.orientation_withheld_reason ?? null),
    positionUncertainty: optionalNumber(v.position_uncertainty_m), orientationUncertainty: optionalNumber(v.orientation_uncertainty_rad),
    mode: string(v.mode), sources: list(v.sources, 3, string), gpsStatus: string(v.gps_status),
    returnRequested: bool(v.return_requested), returnTrigger: optionalText(v.return_trigger),
    scanAvailable: bool(v.scan_available) };
}

export function parseSpatial(value: unknown, now: string) {
  if (value == null) return null;
  const v = object(value);
  const reference = v.reference === null ? null : ref(v.reference);
  const scan = v.scan === null ? null : object(v.scan);
  const cloud = scan && { reference: ref(scan.reference), local: bool(scan.sensor_local), time: time(scan.timestamp_ns, now),
    sensor: string(scan.sensor_id), id: string(scan.scan_id), total: id(scan.total), points: list(scan.points, 1024, vector) };
  if (cloud && (cloud.time !== now || cloud.points.length > cloud.total ||
    (cloud.local ? cloud.reference.segment !== null || cloud.reference.origin !== 'lidar_origin'
      : !sameFrame(cloud.reference, reference)))) invalid('scan binding');
  const c = v.coverage === null ? null : object(v.coverage);
  const coverage = c && { origin: vector(c.grid_origin), size: number(c.voxel_size),
    hits: list(c.hits, 256, vector), supported: list(c.supported, 256, vector) };
  if (coverage && (!reference || coverage.size <= 0)) invalid('ray coverage binding');
  const trajectory = list(v.trajectory, 256, entry => {
    const row = object(entry);
    return { id: id(row.id), previous: row.previous === null ? null : id(row.previous),
      position: vector(row.position), timestamp: time(row.timestamp_ns, now), kind: string(row.kind) };
  });
  const routes = list(v.routes, 2, entry => {
    const row = object(entry);
    const status = string(row.status);
    const name = string(row.name);
    if (!['unknown', 'blocked', 'hazardous', 'provisionally_clear'].includes(status) ||
        !['original', 'alternative'].includes(name)) invalid('route status');
    const points = list(row.points, 256, vector);
    if ((points.length && !reference) || (!points.length && status !== 'unknown')) invalid('route binding');
    return { name, status, points, kind: string(row.kind), truncated: bool(row.truncated),
      distance: optionalNumber(row.distance), reasons: list(row.reasons, 8, string) };
  });
  const zones = list(v.zones, 24, entry => {
    const zone = object(entry);
    const radius = number(zone.radius);
    if (!reference || radius <= 0) invalid('hazard extent');
    return { center: vector(zone.center), radius, severity: string(zone.severity), timestamp: time(zone.timestamp_ns, now) };
  });
  if (!reference && trajectory.length) invalid('trajectory binding');
  const s = v.scenario === null ? null : object(v.scenario);
  const scenario = s && { frame: string(s.frame), origin: string(s.origin), timestamp: time(s.timestamp_ns, now),
    boxes: list(s.boxes, 128, entry => {
      const shape = object(entry);
      const box: Box = { id: string(shape.id), minimum: vector(shape.minimum), maximum: vector(shape.maximum) };
      if (box.minimum.some((component, axis) => component >= box.maximum[axis])) invalid('box extents');
      return box;
    }) };
  const a = v.alternative == null ? null : object(v.alternative);
  const alternative = a && { status: string(a.status), reasons: list(a.reasons, 8, string) };
  return { reference, cloud, coverage, trajectory, routes, zones, scenario, alternative };
}

export type Navigation = NonNullable<ReturnType<typeof parseNavigation>>;
export type SpatialReport = NonNullable<ReturnType<typeof parseSpatial>>;
type PoseSample = { reference: Ref; position: Vec3; timestamp: string; previous: boolean; predicted: boolean };
export type SpatialHistory = { key: string; timestamp: string; samples: PoseSample[]; gap: boolean };

export function appendPose(history: SpatialHistory | null, key: string, now: string, nav: Navigation | null): SpatialHistory | null {
  if (!nav) return null;
  if (history?.key !== key) history = null;
  if (history && BigInt(history.timestamp) >= BigInt(now)) return history;
  const samples = history?.samples ?? [];
  if (!nav.reference || !nav.position || nav.positionTimestamp !== now)
    return { key, timestamp: now, samples, gap: true };
  const last = samples.at(-1);
  return { key, timestamp: now, gap: false, samples: [...samples.slice(-359),
    { reference: nav.reference, position: nav.position, timestamp: now,
      previous: !!last && !history?.gap && nav.continuity && sameFrame(last.reference, nav.reference),
      predicted: nav.positionKind === 'predicted' }] };
}

export function historySegments(history: SpatialHistory | null, reference: Ref | null) {
  return (history?.samples ?? []).flatMap((point, index, points) => point.previous && index > 0 &&
    sameFrame(points[index - 1].reference, reference) && sameFrame(point.reference, reference)
    ? [{ a: points[index - 1].position, b: point.position, predicted: point.predicted || points[index - 1].predicted }] : []);
}

export function mayKeepScan(previous: string, now: string, nav: Navigation, ref: Ref | null, local: boolean) {
  const age = BigInt(now) - BigInt(previous);
  return age >= 0n && age <= 1_200_000_000n && nav.scanAvailable &&
    (local || (sameFrame(ref, nav.reference) && !!nav.orientation && nav.positionTimestamp === now));
}

export type ScanHistory = { clock: string; timestamp: string; scans: NonNullable<SpatialReport['cloud']>[] };
const retainedScanAge = 3_500_000_000n;

export function collectScans(history: ScanHistory | null, clock: string, now: string, nav: Navigation,
  cloud: SpatialReport['cloud']): ScanHistory | null {
  if (!nav.scanAvailable || !nav.reference || !nav.orientation || nav.positionTimestamp !== now ||
      nav.positionKind === 'predicted' || nav.positionUncertainty === null || nav.orientationUncertainty === null) return null;
  const sameDecision = history?.timestamp === now;
  const scans = history?.clock === clock && (nav.continuity || sameDecision)
    ? history.scans.filter(scan => sameFrame(scan.reference, nav.reference) &&
        BigInt(now) - BigInt(scan.time) <= retainedScanAge && BigInt(now) >= BigInt(scan.time))
    : [];
  if (cloud && !cloud.local && cloud.time === now && sameFrame(cloud.reference, nav.reference) &&
      !scans.some(scan => scan.id === cloud.id)) {
    scans.push({ ...cloud, points: cloud.points.filter((_, index) => index % 2 === 0) });
  }
  return { clock, timestamp: now, scans: scans.slice(-4) };
}

export function routePresentation(report: SpatialReport | null | undefined, returnPending: boolean) {
  if (returnPending) return { summary: 'Return control pending the next decision', alternative: null };
  if (!report) return { summary: 'Awaiting a current assessment', alternative: null };
  const original = report.routes.find(route => route.name === 'original');
  let summary = 'Assessed · no return candidate requested';
  if (original) {
    if (original.kind === 'rejected') summary = 'Assessed · return candidate rejected';
    else if (original.status === 'unknown') summary = 'Assessed · route conditions unknown';
    else summary = `Assessed · route ${original.status.replaceAll('_', ' ')}`;
  }
  const alternative = report.alternative?.status === 'no_supported_alternative'
    ? 'No supported alternative'
    : report.alternative ? `Alternative · ${report.alternative.status.replaceAll('_', ' ')}`
      : original ? 'Alternative not evaluated' : null;
  return { summary, alternative };
}

export function cloudWithheldReason(nav: Navigation, cloud: SpatialReport['cloud'] | undefined,
  eligibleCloud: boolean, currentAssessment: boolean) {
  if (!nav.scanAvailable) return 'LiDAR points withheld · no eligible current scan.';
  if (cloud?.local && eligibleCloud) {
    return nav.orientationWithheldReason === 'uncertainty_limit'
      ? 'Estimated LiDAR points withheld · orientation exceeded its uncertainty limit. Select Sensor-local scan to view the returns.'
      : 'Estimated LiDAR points withheld · no compatible current pose. Select Sensor-local scan to view the returns.';
  }
  if (!nav.orientation) return 'Estimated LiDAR points withheld · current frame-compatible orientation unavailable.';
  if (!eligibleCloud) return currentAssessment
    ? 'LiDAR points withheld · this assessment has no compatible scan sample.'
    : 'LiDAR points awaiting a compatible assessment sample.';
  return null;
}
