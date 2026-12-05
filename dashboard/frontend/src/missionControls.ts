import type { State } from './api.ts';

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
