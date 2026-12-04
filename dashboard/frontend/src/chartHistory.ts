import type { Visualization } from './api.ts';

export const MAX_POINTS = 240;
const INTERVAL = 250_000_000n;
type Reading = { value: number; kind: 'observed' | 'inferred'; source: string | null };
type Point = { timestamp: string; elapsed: number; readings: Record<string, Reading> };
export type History = { key: string; points: Point[] };

export function addPoint(history: History | null, visual: Visualization, elapsedNs: string): History {
  const key = JSON.stringify([visual.mission_id, visual.clock_id]);
  const points = history?.key === key ? history.points : [];
  const timestamp = visual.decision_timestamp_ns;
  const last = points.at(-1);
  if (last && BigInt(timestamp) <= BigInt(last.timestamp)) return history!;
  const readings: Point['readings'] = {};
  for (const row of visual.measurements) {
    if (row.value !== null && row.kind !== 'unknown') readings[row.key] = {
      value: row.value, kind: row.kind, source: row.source_timestamp_ns };
  }
  for (const row of visual.sensors) {
    if (row.reliability !== null) readings[`reliability_${row.modality}`] = {
      value: row.reliability, kind: 'observed', source: row.source_timestamp_ns };
  }
  const keys = new Set([...Object.keys(last?.readings ?? {}), ...Object.keys(readings)]);
  const transition = [...keys].some(key => last?.readings[key]?.kind !== readings[key]?.kind);
  if (last && !transition && BigInt(timestamp) - BigInt(last.timestamp) < INTERVAL) return history!;
  return { key, points: [...points.slice(1 - MAX_POINTS), { timestamp,
    elapsed: Number(BigInt(elapsedNs)) / 1e9, readings }] };
}
