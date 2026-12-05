import type { Assessment } from './api.ts';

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
      ? JSON.stringify([row.kind, row.semantic, row.severity, row.state, row.information_kind, historical(row, current)])
      : row.id;
    const members = groups.get(key);
    if (members) members.push(row);
    else groups.set(key, [row]);
  }
  return { groups: [...groups].map(([key, members]) => ({ key, members })), count: visible.length };
}
