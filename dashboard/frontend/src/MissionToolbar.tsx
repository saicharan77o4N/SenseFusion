import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Pause, Play, RotateCcw, SkipForward, Square } from 'lucide-react';
import { active, duration } from './api.ts';
import type { IgniteMode, Speed } from './api.ts';
import { acceptsPlaybackShortcut, formatMissionClock, playbackAction, playbackProgress } from './missionControls.ts';
import { playbackSession as session } from './playback.ts';
import type { View } from './playback.ts';

export const MissionContext = createContext<{ view: View; selection: string; blocked: boolean; igniteMode: IgniteMode } | null>(null);

const stateLabels: Record<string, string> = {
  idle: 'Idle', running: 'Playing', paused: 'Paused', stopped: 'Stopped', completed: 'Ended', failed: 'Error',
};

export function MissionToolbar({ keyboard = false, variant = 'dock' }: { keyboard?: boolean; variant?: 'dock' | 'fullscreen' }) {
  const ctx = useContext(MissionContext);
  const p = ctx?.view.playback;
  const r = p?.runtime;
  const state = r?.state ?? 'idle';
  const seeking = ctx?.view.pending === 'seek';
  const [target, setTarget] = useState<number | null>(null);
  const draft = useRef<number | null>(null);
  const commit = () => {
    const value = draft.current;
    draft.current = null;
    setTarget(null);
    if (value !== null && r?.mission && ctx?.view.seekReason === null && !seeking) {
      session.send({ action: 'seek', target_ns: String(value * 100_000_000), clock_id: r.mission.clock_id });
    }
  };
  const loading = ctx?.view.pending === 'start' || ctx?.view.pending === 'restart' ||
    (ctx?.view.pending === 'connect' && ctx.view.startup?.state === 'loading');
  const blocked = !ctx || ctx.blocked || loading;
  const action = playbackAction(state, ctx?.selection === ctx?.view.selected);
  const disabled = blocked || !ctx?.selection || !!r?.cleanup_uncertain;
  const speed = p ? p.requested_speed === null ? 'unpaced' : String(p.requested_speed) : '1';
  const press = () => {
    if (disabled) return;
    if (action.action === 'start' || (action.action === 'restart' && ctx!.selection === 'ignite' &&
        ctx!.igniteMode !== ctx!.view.igniteMode)) {
      session.send({ action: 'start', mission: ctx!.selection,
        ...(ctx!.selection === 'ignite' ? { ignite_mode: ctx!.igniteMode } : {}) });
    }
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
  const stateText = seeking ? 'Seeking' : loading ? 'Loading' : stateLabels[state] ?? state;
  const max = Math.round(Number(end ?? 0) / 100_000_000);
  const phaseStart = ctx.view.selected === 'ignite' ? 750 : ctx.view.selected === 'return_validation' ? 60 : null;
  const returnPhase = phaseStart !== null && max > phaseStart;
  const estimated = ctx.view.visualization?.returnExecution?.remainingSeconds != null || (returnPhase && state !== 'completed');
  const seekReason = !showTime || ctx.view.selected !== 'ignite' ? 'Seeking is available during IGNITE exploration.'
    : ctx.view.seekReason === undefined ? 'Start the mission to seek.' : ctx.view.seekReason;
  const shown = target ?? Math.min(750, max, Math.round(Number(elapsed ?? 0) / 100_000_000));
  return <div className={`mission-toolbar mission-toolbar-${variant}`} role="group" aria-label="Shared mission playback">
    <div className="dock-progress-track" title={seekReason ?? 'Seek to mission time'}>
      {progress !== null && (seekReason === null || seeking ? <input className="dock-seek" type="range" min={0}
        style={returnPhase ? { width: (phaseStart! / max) * 100 + '%' } : undefined}
        max={Math.min(max, 750)} step={1} value={shown} disabled={blocked} aria-label="Seek to mission time"
        aria-valuetext={duration(String(shown * 100_000_000))}
        onChange={event => { draft.current = event.currentTarget.valueAsNumber; setTarget(draft.current); }}
        onPointerUp={commit} onPointerCancel={() => { draft.current = null; setTarget(null); }}
        onKeyUp={event => { if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'].includes(event.key)) commit(); }}
        onBlur={commit} /> : <div className="dock-progress" role="progressbar"
        aria-label={returnPhase ? 'Mission progress, including simulated return' : 'Mission progress'}
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress * 100)}>
        <div className="dock-progress-fill" style={{ width: progress * 100 + '%' }} />
      </div>)}
      {returnPhase && <div className="dock-return-segment" style={{ width: (max - phaseStart!) / max * 100 + '%' }}
        title="Simulated return" aria-label="Simulated return timeline segment" />}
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
          {target === null ? clock.elapsed : duration(String(target * 100_000_000))}{clock.total ? <span className="toolbar-duration"> / {clock.total}{estimated ? ' est.' : ''}</span> : null}
        </span>
        {seeking && <span role="status">Restoring mission state…</span>}
        {!seeking && showTime && ctx.view.selected === 'ignite' && seekReason && <small>{seekReason}</small>}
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
