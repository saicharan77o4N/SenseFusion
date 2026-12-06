import type { Modality, Visualization } from './api.ts';

export const captions: Record<string, string> = {
  person: 'Human presence', fire: 'Fire activity', smoke: 'Smoke', thermal_hazard: 'Thermal hazard',
  distress: 'Acoustic distress', explosion_like: 'Explosion-like sound', gas_co: 'Carbon monoxide',
  gas_h2s: 'Hydrogen sulfide', gas_oxygen: 'Oxygen hazard', temperature_hazard: 'Environmental temperature',
  human_presence: 'Human presence', combustion_activity: 'Combustion activity',
  combustion_environment: 'Combustion environment',
};
export const human = (value: string) => value.replaceAll('_', ' ');
export const score = (value: number | null | undefined) => value == null ? 'Unavailable' : value.toFixed(2);
type FusionRow = Visualization['fusion'][number];
type Sensor = Visualization['sensors'][number];
type Estimate = Visualization['missing'][number];

export function missionConditions(visual: Visualization) {
  const imported = visual.mission_id.startsWith('import_');
  const core = imported ? ['person', 'fire', 'smoke'] : ['person', 'fire', 'smoke', 'thermal_hazard'];
  return imported || visual.mission_id === 'ignite_hybrid_0001'
    ? { relevant: core.flatMap(task => visual.fusion.filter(row => row.task === task)),
        other: visual.fusion.filter(row => !core.includes(row.task)) }
    : { relevant: visual.fusion, other: [] };
}

export function conditionInference(visual: Visualization, task: string) {
  const key = task === 'person' ? 'human_presence' : task === 'thermal_hazard' ? task : null;
  return visual.missing.find(row => row.kind === 'inferred' && row.key === key);
}

export function evidenceState(row: FusionRow, inferred: boolean) {
  const eligible = row.contributions.filter(item => item.eligible);
  if (eligible.some(item => item.polarity === 'positive' && !item.cached)) return 'Observed';
  if (eligible.some(item => item.polarity === 'positive')) return 'Historical support';
  if (eligible.some(item => item.polarity === 'negative' && !item.cached)) return 'Supported negative';
  if (eligible.some(item => item.polarity === 'negative')) return 'Historical negative';
  return inferred ? 'Inferred separately' : 'Insufficient evidence';
}

export function nodesFor(row: FusionRow, sensors: Sensor[]) {
  const relevant = new Set([...row.contributions.map(item => item.modality), ...row.reasons
    .filter(reason => reason.includes(':')).map(reason => reason.split(':')[0])]);
  return sensors.filter(sensor => relevant.has(sensor.modality)).map(sensor => {
    const contributions = row.contributions.filter(item => item.modality === sensor.modality);
    const signal = contributions.some(item => item.eligible && item.weight != null && item.weight > 0 &&
      ['positive', 'negative'].includes(item.polarity));
    const state = signal ? 'Contributing' : sensor.availability === 'unavailable' || sensor.delivery === 'unavailable'
      ? 'Unavailable' : contributions.some(item => !item.eligible) || sensor.eligibility === 'ineligible'
        ? 'Ineligible' : 'No contribution';
    return { sensor, contributions, state };
  });
}

const targets: Record<string, Modality[]> = {
  co_ppm: ['gas'], h2s_ppm: ['gas'], oxygen_percent: ['gas'], temperature_c: ['temperature'],
  human_presence: ['rgb'], thermal_hazard: ['thermal'], combustion_activity: ['rgb'],
  combustion_environment: ['gas', 'temperature'],
};

export function affectedEstimates(visual: Visualization) {
  const impaired = new Set(visual.sensors.filter(sensor => sensor.source !== 'unavailable' &&
    (['unavailable', 'invalid', 'failed', 'stale', 'recovering'].includes(sensor.health) ||
      ['recovering', 'unavailable'].includes(sensor.recovery ?? '') || sensor.eligibility === 'ineligible'))
    .map(sensor => sensor.modality));
  return visual.missing.flatMap(row => {
    const affected = (targets[row.key] ?? []).filter(sensor => impaired.has(sensor));
    return row.kind === 'inferred' || (row.kind === 'unknown' && affected.length) ? [{ row, affected }] : [];
  });
}

export function estimateText(row: Estimate) {
  if (row.kind === 'unknown') return 'Estimate withheld';
  if (row.value === null) return row.kind === 'inferred' ? 'Inferred evidence' : 'Observed evidence';
  return row.units ? row.value.toFixed(2) + ' ' + row.units : 'Heuristic support ' + score(row.value);
}

export function recoveryStages(sensor: Sensor, report: string | null) {
  const delivered = sensor.source_timestamp_ns !== null && sensor.availability === 'healthy' &&
    !['unavailable', 'blackout', 'frozen'].includes(sensor.delivery ?? '');
  const fresh = delivered && ['healthy', 'recovering'].includes(sensor.freshness);
  const recovered = fresh && sensor.recovery_factor === 1 && ['restored', 'normal'].includes(sensor.recovery ?? '');
  return [
    { label: 'Measurement delivery', value: delivered ? 'Available' : 'Awaiting delivery' },
    { label: 'Freshness', value: fresh ? 'Validated' : 'Awaiting validation' },
    { label: 'Reliability recovery', value: recovered ? 'Validated' :
      sensor.recovery_factor == null ? 'Awaiting evidence' : score(sensor.recovery_factor) + ' recovery factor' },
    { label: 'Recalibration', value: report ?? 'Unavailable for this run' },
    { label: 'Reintegration', value: recovered && sensor.eligibility === 'eligible' ? 'Eligible' : 'Awaiting eligibility' },
  ];
}
