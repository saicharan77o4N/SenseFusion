import { createContext, useContext, useEffect, useRef } from 'react';
import { Pause, Play, RotateCcw, SkipForward, Square } from 'lucide-react';
import { active } from './api.ts';
import type { Speed } from './api.ts';
import { acceptsPlaybackShortcut, formatMissionClock, playbackAction, playbackProgress } from './missionControls.ts';
import { playbackSession as session } from './playback.ts';
import type { View } from './playback.ts';

export const MissionContext = createContext<{ view: View; selection: string; blocked: boolean } | null>(null);

const stateLabels: Record<string, string> = {
  idle: 'Idle', running: 'Playing', paused: 'Paused', stopped: 'Stopped', completed: 'Ended', failed: 'Error',
};

export function MissionToolbar({ keyboard = false, variant = 'dock' }: { keyboard?: boolean; variant?: 'dock' | 'fullscreen' }) {
  const ctx = useContext(MissionContext);
  const p = ctx?.view.playback;
  const r = p?.runtime;
  const state = r?.state ?? 'idle';
  const loading = ctx?.view.pending === 'start' || ctx?.view.pending === 'restart' ||
    (ctx?.view.pending === 'connect' && ctx.view.startup?.state === 'loading');
  const blocked = !ctx || ctx.blocked || loading;
  const action = playbackAction(state, ctx?.selection === ctx?.view.selected);
  const disabled = blocked || !ctx?.selection || !!r?.cleanup_uncertain;
  const speed = p ? p.requested_speed === null ? 'unpaced' : String(p.requested_speed) : '1';
  const press = () => {
    if (disabled) return;
    if (action.action === 'start') session.send({ action: 'start', mission: ctx!.selection });
    else session.send({ action: action.action });
  };
  const shortcut = useRef({ disabled, press });
  shortcut.current = { disabled, press };
  useEffect(() => {
    if (!keyboard) return;
    const handle = (event: KeyboardEvent) => {
      if (event.code !== 'Space' || event.repeat || event.altKey || event.ctrlKey || event.metaKey ||
          event.defaultPrevented || shortcut.current.disabled || !acceptsPlaybackShortcut(event.target)) return;
      event.preventDefault();
      shortcut.current.press();
    };
    window.addEventListener('keydown', handle);
    return () => window.removeEventListener('keydown', handle);
  }, [keyboard]);
  if (!ctx) return null;
  const startup = ctx.view.startup;
  const showTime = !loading && ctx.selection === ctx.view.selected;
  const end = showTime ? r?.duration_ns : undefined;
  const elapsed = showTime ? r?.elapsed_ns : undefined;
  const progress = playbackProgress(elapsed, end, state);
  const clock = formatMissionClock(elapsed, end, showTime);
  const stateText = loading ? 'Loading' : stateLabels[state] ?? state;
  return <div className={`mission-toolbar mission-toolbar-${variant}`} role="group" aria-label="Shared mission playback">
    <div className="dock-progress-track" title={progress === null ? 'Mission duration unavailable' : 'Read-only mission progress'}>
      {progress !== null && <progress className="dock-progress" aria-label="Mission progress" max={1} value={progress} />}
    </div>
    <div className="dock-bar">
      <div className="dock-transport">
        <button type="button" className="dock-icon-btn" aria-label="Restart" title="Restart mission (fresh clock)"
          disabled={blocked || !ctx.view.selected || r?.cleanup_uncertain}
          onClick={() => session.send({ action: 'restart', paused: state === 'paused' })}>
          <RotateCcw aria-hidden="true" />
        </button>
        <button type="button" className="primary playback-main" disabled={disabled} onClick={press}
          aria-keyshortcuts="Space" title={`${loading ? 'Initializing mission' : action.label} (Space)`}>
          {action.action === 'pause' && !loading ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
          <span>{loading ? 'Initializing…' : action.label}</span>
        </button>
        <button type="button" className="dock-icon-btn" aria-label="Single step" title="Single step (advance one decision while paused)"
          disabled={blocked || state !== 'paused'} onClick={() => session.send({ action: 'step' })}>
          <SkipForward aria-hidden="true" />
        </button>
        <button type="button" className="dock-icon-btn" aria-label="Stop" title="Stop mission"
          disabled={blocked || !active(p ?? null)} onClick={() => session.send({ action: 'stop' })}>
          <Square aria-hidden="true" />
        </button>
      </div>
      <div className="dock-readout">
        <span className={'state ' + state}>{stateText}</span>
        <span className="toolbar-time" title={showTime && r?.last_timestamp_ns ? r.last_timestamp_ns + ' ns' : undefined}>
          {clock.elapsed}{clock.total ? <span className="toolbar-duration"> / {clock.total}</span> : null}
        </span>
        {variant === 'fullscreen' && loading && <span className="startup-stage" role="status">
          {startup?.stage ?? 'Contacting the mission owner'}{startup ? ` · ${Math.floor(startup.elapsed_ms / 1000)} s elapsed` : ''}
        </span>}
      </div>
      <div className="dock-speed">
        <label className="toolbar-speed">Speed <select value={speed} disabled={blocked || !p}
          onChange={event => session.send({ action: 'set_speed', speed: event.target.value === 'unpaced' ? null : Number(event.target.value) as Speed })}>
          <option value="0.5">0.5×</option><option value="1">1×</option><option value="2">2×</option>
          <option value="4">4×</option><option value="unpaced">Unpaced</option>
        </select></label>
      </div>
    </div>
  </div>;
}
