import { useState, useSyncExternalStore } from 'react';
import type { ReactNode } from 'react';
import {
  Activity, ArrowUpRight, AudioLines, Crosshair, Flame, Layers3, Map, Navigation,
  Pause, Play, Radio, RotateCcw, ScanLine, ShieldAlert, SkipForward, Square,
} from 'lucide-react';
import { active, duration } from './api.ts';
import type { Speed } from './api.ts';
import { playbackSession as session } from './playback.ts';
import { CameraPanel } from './CameraPanel';
import { NativeVideoPair } from './NativeVideoPair';

function Panel({ id, title, icon, action, children }: {
  id: string; title: string; icon: ReactNode; action?: ReactNode; children: ReactNode;
}) {
  return <section id={id} className="panel" aria-labelledby={`${id}-title`}>
    <div className="panel-heading">
      <h2 id={`${id}-title`}>{icon}{title}</h2>
      {action}
    </div>
    {children}
  </section>;
}

function Metric({ label, children }: { label: string; children: ReactNode }) {
  return <div className="metric"><dt>{label}</dt><dd>{children}</dd></div>;
}

const reserved = [
  { id: 'sensors', title: 'Sensor health', icon: <Radio />, description: 'Sensor availability, reliability and recovery cues.' },
  { id: 'fusion', title: 'Fusion evidence', icon: <AudioLines />, description: 'Observed, inferred and unknown evidence.' },
  { id: 'incidents', title: 'Incidents', icon: <ShieldAlert />, description: 'Incident priorities and localization provenance.' },
  { id: 'navigation', title: 'Navigation', icon: <Navigation />, description: 'Position uncertainty, segment continuity and route status.' },
];

const speedOptions = [['0.5', '0.5×'], ['1', '1×'], ['2', '2×'], ['4', '4×'], ['unpaced', 'Unpaced']];

export default function App() {
  const view = useSyncExternalStore(session.subscribe, session.snapshot);
  const [preferred, setPreferred] = useState<string | null>(null);
  const p = view.playback;
  const r = p?.runtime;
  const state = r?.state ?? 'idle';
  const running = state === 'running';
  const paused = state === 'paused';
  const isActive = active(p);
  const connected = view.connection === 'online';
  const selection = (isActive ? view.selected : preferred ?? view.selected) ?? view.missions[0]?.id ?? '';
  const source = view.missions.find(mission => mission.id === selection);
  const automatic = view.pending === 'poll' || view.pending === 'assess' || view.pending === 'refresh_cameras';
  const blocked = !connected || Boolean(view.pending && (!automatic || view.queued));
  const canOpen = !blocked && !r?.cleanup_uncertain;
  const canAssess = !blocked && !!r?.hasCurrent && !r?.pending_return_control;
  const speed = p ? p.requested_speed === null ? 'unpaced' : String(p.requested_speed) : '1';

  return <>
    <a className="skip-link" href="#mission">Skip to mission controls</a>
    <header className="topbar">
      <div className="container topbar-inner">
        <a className="brand" href="/" aria-label="SenseFusion home">
          <span className="brand-icon"><Flame aria-hidden="true" /></span>
          <span>Sense<span className="accent">Fusion</span><small>RESCUE OPERATIONS</small></span>
        </a>
        <div className="flex flex-wrap items-center gap-4">
          <span className={`connection ${view.connection}`}><span aria-hidden="true" />
            {connected ? 'Connected' : view.connection === 'connecting' ? 'Checking connection' : 'Disconnected'}
          </span>
          <a className="fallback" href="/classic">Classic console <ArrowUpRight aria-hidden="true" /></a>
        </div>
      </div>
    </header>
    <main className="container">
      <div className="intro">
        <div><p className="eyebrow"><ScanLine aria-hidden="true" /> MISSION OPERATIONS</p>
          <h1>Disaster response console</h1></div>
        <p className="intro-note">Local prototype for simulated and recorded replay. Assessment reports are for operator review.</p>
      </div>
      <dl className="metrics">
        <Metric label="Mission state"><span className={`state ${state}`}>{state}</span></Metric>
        <Metric label="Mission elapsed">{duration(r?.elapsed_ns)}</Metric>
        <Metric label="Published decisions">{r?.processed_ticks ?? '—'}</Metric>
        <Metric label="Achieved playback">{p?.achieved_speed == null ? '—' : `${p.achieved_speed.toFixed(2)}×`}</Metric>
      </dl>
      <div className="notice" role="status">
        {view.message || (view.queued ? 'Operator command queued.' : view.pending && !automatic ? 'Processing operator request…' : '')}
        {view.suspended && running && connected && !view.pending &&
          <button onClick={() => session.continuePolling()}>Continue polling</button>}
        {view.connection === 'offline' && <button onClick={() => session.send({ action: 'connect' })}>Reconnect</button>}
      </div>
      {r?.errors.map((error, index) =>
        <p className="error" role="alert" key={index}>{error.stage} · {error.message}</p>)}
      {r?.cleanup_uncertain && <p className="error" role="alert">Resource cleanup is uncertain. Restart the dashboard server before opening a mission.</p>}
      <div className="workspace">
        <Panel id="mission" title="Mission control" icon={<Activity />}>
          <div className="mission-body">
            <label htmlFor="source">Mission source</label>
            <select id="source" value={selection} disabled={!connected || isActive || !!view.pending}
              onChange={event => setPreferred(event.target.value)}>
              {!view.missions.length && <option value="">Select a mission</option>}
              {view.missions.map(mission => <option value={mission.id} key={mission.id}>{mission.label}</option>)}
            </select>
            <p className="source-note">{source?.mode === 'synthetic' ? 'Synthetic sensor evidence'
              : source ? 'Independent recorded replay' : 'Waiting for mission catalog'}</p>
            <label htmlFor="speed">Playback speed</label>
            <select id="speed" value={speed} disabled={blocked || !view.selected}
              onChange={event => session.send({ action: 'set_speed',
                speed: event.target.value === 'unpaced' ? null : Number(event.target.value) as Speed })}>
              {speedOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <div className="controls">
              <button className="primary" disabled={!canOpen || isActive || !source}
                onClick={() => session.send({ action: 'start', mission: selection })}><Play /> Start</button>
              <button disabled={blocked || !running} onClick={() => session.send({ action: 'pause' })}><Pause /> Pause</button>
              <button disabled={blocked || !paused} onClick={() => session.send({ action: 'resume' })}><Play /> Resume</button>
              <button disabled={blocked || !paused} onClick={() => session.send({ action: 'step' })}><SkipForward /> Single step</button>
              <button disabled={blocked || !isActive} onClick={() => session.send({ action: 'stop' })}><Square /> Stop</button>
              <button disabled={!canOpen || !view.selected} onClick={() => {
                setPreferred(view.selected);
                session.send({ action: 'restart' });
              }}><RotateCcw /> Restart</button>
            </div>
          </div>
          <dl className="mission-meta">
            <div><dt>Mission ID</dt><dd>{r?.mission?.mission_id ?? '—'}</dd></div>
            <div><dt>Clock</dt><dd>{r?.mission?.clock_id ?? '—'}</dd></div>
            <div><dt>{r?.time_basis === 'recorded_epoch_ns' ? 'Epoch time (ns)' : 'Mission time (ns)'}</dt><dd>{r?.last_timestamp_ns ?? '—'}</dd></div>
            <div><dt>Playback lag</dt><dd>{duration(p?.last_release_lag_ns)}</dd></div>
          </dl>
        </Panel>
        <div aria-label="Recorded footage">
          {source?.mode === 'recorded_perception' && <div className="camera-mode">
            <label htmlFor="camera-mode">Footage mode</label>
            <select id="camera-mode" value={view.evidenceVideo ? 'evidence' : 'raw'}
              disabled={blocked}
              onChange={event => session.setEvidenceVideo(event.target.value === 'evidence')}>
              <option value="raw">Native raw preview</option>
              <option value="evidence">Synchronized evidence (JPEG)</option>
            </select>
          </div>}
          {p && isActive && view.selected === 'fire' && connected && !view.evidenceVideo &&
            r?.recording_alignment && r.mission
            ? <NativeVideoPair key={r.mission.clock_id} playback={p} suspended={view.suspended} />
            : <div className="camera-grid">
                <CameraPanel name="rgb" cameras={view.evidenceVideo ? view.cameras : null} recorded={view.selected === 'fire'} />
                <CameraPanel name="thermal" cameras={view.evidenceVideo ? view.cameras : null} recorded={view.selected === 'fire'} />
              </div>}
        </div>
      </div>
        <Panel id="spatial" title="Mission map" icon={<Map />} action={<span className="tag">Planned</span>}>
          <div className="map-placeholder">
            <span><Crosshair aria-hidden="true" /></span>
            <h3>3D visualization</h3>
            <p>Reserved for frame-aware localization, routes and spatial evidence.</p>
          </div>
          <div className="assessment">
            <div><h3><Layers3 aria-hidden="true" /> Current processed assessment</h3>
              <p>{view.assessment ? `Report verified at ${duration(r?.elapsed_ns)} mission elapsed.` : 'No current report.'}</p></div>
            <button disabled={!canAssess} onClick={() => session.send({ action: 'assess', force: true })}>Assess current tick</button>
          </div>
        </Panel>
      <div className="evidence" aria-label="Planned evidence views">
        {reserved.map(({ id, title, icon, description }) =>
          <Panel key={id} id={id} title={title} icon={icon} action={<span className="tag">Planned</span>}>
            <p>{description}</p>
          </Panel>)}
      </div>
    </main>
  </>;
}
