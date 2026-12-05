import { createContext, useContext, useEffect, useRef } from 'react';
import { Pause, Play, RotateCcw, SkipForward, Square } from 'lucide-react';
import { active, duration } from './api.ts';
import type { Speed } from './api.ts';
import { acceptsPlaybackShortcut, playbackAction } from './missionControls.ts';
import { playbackSession as session } from './playback.ts';
import type { View } from './playback.ts';

export const MissionContext = createContext<{ view: View; selection: string; blocked: boolean } | null>(null);

export function MissionToolbar({ keyboard = false }: { keyboard?: boolean }) {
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
  return <div className="mission-toolbar" role="group" aria-label="Shared mission playback">
    <button className="primary playback-main" disabled={disabled} onClick={press} aria-keyshortcuts="Space">
      {action.action === 'pause' && !loading ? <Pause /> : <Play />}{loading ? 'Initializing…' : action.label}
    </button>
    <button disabled={blocked || !ctx.view.selected || r?.cleanup_uncertain} onClick={() => session.send({ action: 'restart', paused: state === 'paused' })}>
      <RotateCcw /> Restart
    </button>
    <button disabled={blocked || state !== 'paused'} onClick={() => session.send({ action: 'step' })}><SkipForward /> Single step</button>
    <button disabled={blocked || !active(p ?? null)} onClick={() => session.send({ action: 'stop' })}><Square /> Stop</button>
    <label className="toolbar-speed">Speed <select value={speed} disabled={blocked || !p}
      onChange={event => session.send({ action: 'set_speed', speed: event.target.value === 'unpaced' ? null : Number(event.target.value) as Speed })}>
      <option value="0.5">0.5×</option><option value="1">1×</option><option value="2">2×</option>
      <option value="4">4×</option><option value="unpaced">Unpaced</option>
    </select></label>
    <span className={'state ' + state}>{loading ? 'Loading' : state === 'completed' ? 'Ended' : state === 'running' ? 'Playing' : state === 'failed' ? 'Error' : state}</span>
    <span className="toolbar-time" title={showTime && r?.last_timestamp_ns ? r.last_timestamp_ns + ' ns' : undefined}>{duration(elapsed)}</span>
    {!!end && BigInt(end) > 0n && elapsed !== null && elapsed !== undefined &&
      <progress aria-label="Mission progress" max={1} value={state === 'completed' ? 1 : Math.min(1, Number(BigInt(elapsed)) / Number(BigInt(end)))} />}
    {loading && <p className="startup-stage" role="status">{startup?.stage ?? 'Contacting the mission owner'}
      {startup && ' · ' + Math.floor(startup.elapsed_ms / 1000) + ' s elapsed'}</p>}
  </div>;
}
