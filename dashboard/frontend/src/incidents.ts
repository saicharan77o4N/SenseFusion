import type { Assessment } from './api.ts';
import { sameFrame } from './spatial.ts';

export type IncidentView = NonNullable<Assessment['incidents']>['rows'][number];
export type IncidentFilters = { kind: string; severity: string; state: string; information: string };
export const allIncidents: IncidentFilters = { kind: '', severity: '', state: '', information: '' };

export const incidentLabels: Record<string, string> = { person: 'Person', fire: 'Fire', smoke: 'Smoke',
  thermal_hazard: 'Thermal hazard', hazardous_gas: 'Hazardous gas', temperature_alert: 'Temperature alert',
  distress: 'Acoustic distress', explosion_like: 'Explosion-like sound' };

export function historical(row: IncidentView, current: boolean) {
  return !current || row.state === 'stale' || row.state === 'resolved' ||
    (row.evidence.length > 0 && row.evidence.every(source => source.cached));
}

export function localizedAt(row: IncidentView, reference: Parameters<typeof sameFrame>[0], now: string | undefined) {
  const location = row.location;
  return !!location && !!now && row.state === 'active' && row.information_kind === 'observed' &&
    !historical(row, true) && location.timestamp === now && sameFrame(reference, {
      frame: location.coordinate_frame, origin: location.position_origin, segment: location.segment,
    });
}

export function presentIncidents(rows: IncidentView[], filters: IncidentFilters, current: boolean, grouped: boolean) {
  const visible = rows.filter(row => (!filters.kind || row.kind === filters.kind) &&
    (!filters.severity || row.severity === filters.severity) && (!filters.state || row.state === filters.state) &&
    (!filters.information || (filters.information === 'historical'
      ? historical(row, current) : row.information_kind === filters.information)));
  visible.sort((a, b) => Number(a.state === 'resolved') - Number(b.state === 'resolved') ||
    (b.priority ?? -1) - (a.priority ?? -1) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const groups = new Map<string, IncidentView[]>();
  for (const row of visible) {
    const groupable = grouped && !row.location && row.information_kind !== 'unknown' &&
      (['fire', 'smoke', 'distress', 'explosion_like'].includes(row.kind) ||
        row.evidence.some(source => source.modality === 'audio'));
    const key = groupable
      ? JSON.stringify([row.kind, row.semantic, row.severity, row.state, row.information_kind, historical(row, true)])
      : row.id;
    const members = groups.get(key);
    if (members) members.push(row);
    else groups.set(key, [row]);
  }
  return { groups: [...groups].map(([key, members]) => ({ key, members })), count: visible.length };
}

export const rescueCategories: Record<string, string> = {
  person: 'Persons', fire: 'Fire and smoke', smoke: 'Fire and smoke', thermal_hazard: 'Thermal hazards',
  temperature_alert: 'Thermal hazards', hazardous_gas: 'Hazardous gases', distress: 'Acoustic hazards',
  explosion_like: 'Acoustic hazards',
};

export function consolidateIncidents(groups: ReturnType<typeof presentIncidents>['groups'], current: boolean) {
  const categories = new Map<string, typeof groups>();
  const uncertain = [];
  for (const group of groups) {
    const first = group.members[0];
    if (first.information_kind === 'unknown') { uncertain.push(group); continue; }
    const category = rescueCategories[first.kind] ?? 'Other reports';
    const existing = categories.get(category) ?? [];
    existing.push(group);
    categories.set(category, existing);
  }
  return { uncertain, categories: [...categories].map(([title, groups]) => {
    const rows = groups.flatMap(group => group.members);
    return { title, groups, reports: rows.length, tracks: new Set(rows.flatMap(row => row.track === null ? [] : [row.track])).size,
      current: rows.filter(row => !historical(row, current) && row.state === 'active' && row.information_kind === 'observed').length,
      earlier: rows.filter(row => historical(row, current)).length, localized: rows.filter(row => !!row.location).length,
      inferred: rows.filter(row => row.information_kind === 'inferred').length };
  }) };
}
