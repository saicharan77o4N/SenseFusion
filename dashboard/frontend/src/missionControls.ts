import { duration } from './api.ts';
import type { State } from './api.ts';
import type { SpatialReport } from './spatial.ts';

export function playbackAction(state: State, restart: boolean) {
  if (state === 'running') return { label: 'Pause', action: 'pause' } as const;
  if (state === 'paused') return { label: 'Resume', action: 'resume' } as const;
  if (state === 'completed' && restart) return { label: 'Replay', action: 'restart' } as const;
  return { label: 'Play', action: 'start' } as const;
}

export function acceptsPlaybackShortcut(target: EventTarget | null) {
  return !(typeof Element !== 'undefined' && target instanceof Element && target.closest(
    'button, input, select, textarea, summary, a[href], video, [contenteditable], [role="button"], [role="slider"], [role="combobox"]'));
}

export function playbackProgress(elapsedNs: string | null | undefined, durationNs: string | null | undefined, state: State) {
  if (!durationNs || elapsedNs == null) return null;
  const total = BigInt(durationNs);
  if (total <= 0n) return null;
  if (state === 'completed') return 1;
  return Math.max(0, Math.min(1, Number(BigInt(elapsedNs)) / Number(total)));
}

export function formatMissionClock(elapsedNs: string | null | undefined, durationNs: string | null | undefined, showTime: boolean) {
  if (!showTime) return { elapsed: '—', total: null as string | null };
  const hasDuration = Boolean(durationNs && BigInt(durationNs) > 0n);
  return { elapsed: duration(elapsedNs), total: hasDuration ? duration(durationNs) : null };
}

export function missionTimestamp(ns: string, origin = 0n) {
  const delta = BigInt(ns) - origin;
  if (delta < 0n) return 'Before mission start';
  return `${String(delta / 60_000_000_000n).padStart(2, '0')}:${String(delta / 1_000_000_000n % 60n).padStart(2, '0')}.${String(delta / 1_000_000n % 1_000n).padStart(3, '0')}`;
}

export function spatialVerdictBadge(report: SpatialReport | null | undefined, returnPending: boolean) {
  if (returnPending) return { label: 'Return pending', tone: 'inferred' } as const;
  if (!report) return { label: 'Awaiting', tone: 'muted' } as const;
  const original = report.routes.find(route => route.name === 'original');
  if (!original) return { label: 'Assessed', tone: 'observed' } as const;
  if (original.kind === 'rejected') return { label: 'Rejected', tone: 'failed' } as const;
  if (original.status === 'blocked' || original.status === 'hazardous') {
    return { label: original.status === 'blocked' ? 'Blocked' : 'Hazardous', tone: 'failed' } as const;
  }
  if (original.status === 'unknown') return { label: 'Unknown', tone: 'inferred' } as const;
  return { label: 'Provisionally clear', tone: 'observed' } as const;
}
