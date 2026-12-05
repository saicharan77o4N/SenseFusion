import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { ReactNode } from 'react';
import { Activity, ArrowUpRight, AudioLines, Flame, Map as MapIcon, PanelLeftClose, PanelLeftOpen, Radio, ShieldAlert, TerminalSquare } from 'lucide-react';
import { active, duration } from './api.ts';
import { playbackSession as session } from './playback.ts';
import { CameraPanel } from './CameraPanel';
import { NativeVideoPair } from './NativeVideoPair';
import { SensorDetails, SensorTrends } from './SensorPanels';
import { FusionPanel, IncidentPanel } from './IntelligencePanels';
import { FusionOverview, Reconstruction, RecoveryFlow } from './OperatorIntelligence';
import { SpatialPanel } from './SpatialPanel';
import { ActionHistory, FaultPanel } from './FaultPanel';
import { MissionContext, MissionToolbar } from './MissionToolbar';
import { Presentation, usePresentation } from './presentation.ts';
import { FullscreenTracker, VisualizationFrame } from './VisualizationFrame';
import { consolidateIncidents, presentIncidents, allIncidents } from './incidents.ts';

const pages = [
  ['overview', 'Mission Overview', Activity], ['sensors', 'Sensor Intelligence', Radio],
  ['ai', 'AI Intelligence', AudioLines], ['spatial', 'Spatial Intelligence', MapIcon],
  ['rescue', 'Rescue Intelligence', ShieldAlert], ['diagnostics', 'Diagnostics', TerminalSquare],
] as const;
type Page = (typeof pages)[number][0];
const readPage = (): Page => pages.find(([id]) => '#' + id === window.location.hash)?.[0] ?? 'overview';
const percentile95 = (values: number[]) => [...values].sort((a, b) => a - b)[Math.ceil(values.length * .95) - 1];

function Card({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return <section className="panel work-card">
    <header className="panel-heading"><h2>{title}</h2>{action}</header>
    {children}
  </section>;
}

function Cameras({ disabled }: { disabled: boolean }) {
  const view = session.snapshot();
  const p = view.playback;
  const [overlays, setOverlays] = usePresentation('camera-overlays', true);
  const [contained, setContained] = usePresentation('camera-fit', true);
  const fit = <button aria-pressed={contained} onClick={() => setContained(value => !value)}>Fit to screen</button>;
  const overlay = <label className="toggle-label"><input type="checkbox" checked={overlays}
    onChange={event => setOverlays(event.target.checked)} /> Detection overlays</label>;
  const analyzedTools = <>{fit}{overlay}</>;
  return <VisualizationFrame title="Camera pair" className="camera-pair" tools={<>
    <select aria-label="Footage mode" value={view.evidenceVideo ? 'evidence' : 'raw'} disabled={disabled}
      onChange={event => session.setEvidenceVideo(event.target.value === 'evidence')}>
      <option value="raw">Native raw preview</option>
      <option value="evidence">Analyzed frames</option>
    </select>
    {view.evidenceVideo ? analyzedTools : fit}
  </>}>
    {p && active(p) && !view.evidenceVideo && p.runtime.recording_alignment && p.runtime.mission
      ? <NativeVideoPair key={p.runtime.mission.clock_id} playback={p} suspended={view.suspended} contained={contained} fitControl={fit} />
      : <><p className="source-note">Analyzed frames are bound to the published frame identity and source time.</p>
        <div className="camera-grid">
          <CameraPanel name="rgb" cameras={view.cameras} recorded overlays={overlays} contained={contained} expandedTools={analyzedTools} />
          <CameraPanel name="thermal" cameras={view.cameras} recorded overlays={overlays} contained={contained} expandedTools={analyzedTools} />
        </div></>}
  </VisualizationFrame>;
}

export default function App() {
  const view = useSyncExternalStore(session.subscribe, session.snapshot);
  const [page, setPage] = useState<Page>(readPage);
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 1200);
  const [preferred, setPreferred] = useState<string | null>(null);
  const [expandedCount, setExpandedCount] = useState(0);
  const trackFullscreen = useCallback((delta: number) => setExpandedCount(count => Math.max(0, count + delta)), []);
  const preferences = useRef(new Map<string, unknown>());
  const frameTimings = useRef<number[]>([]);
  const p = view.playback;
  const r = p?.runtime;
  const running = r?.state === 'running';
  const live = active(p);
  const paused = r?.state === 'paused';
  const connected = view.connection === 'online';
  const selection = (live ? view.selected : preferred ?? view.selected) ?? view.missions[0]?.id ?? '';
  const source = view.missions.find(mission => mission.id === selection);
  const automatic = ['poll', 'assess', 'refresh_cameras'].includes(view.pending ?? '');
  const blocked = !connected || Boolean(view.pending && (!automatic || view.queued));
  const loading = view.pending === 'start' || view.pending === 'restart' ||
    (view.pending === 'connect' && view.startup?.state === 'loading');
  const assessBusy = view.assessmentFeedback?.state === 'pending' || view.pending === 'assess';
  const assessAction = <button disabled={blocked || assessBusy || !r?.hasCurrent || !!r.pending_return_control}
    onClick={() => session.send({ action: 'assess', force: true })}>{assessBusy ? 'Assessing…' : 'Assess current tick'}</button>;
  const feedback = view.assessmentFeedback && <p className={'assessment-feedback ' + view.assessmentFeedback.state}
    role={view.assessmentFeedback.state === 'error' ? 'alert' : 'status'}>{view.assessmentFeedback.message}</p>;
  const nav = view.visualization?.navigation;
  const currentIncident = !!view.incidentReport && view.incidentReport === view.assessment;
  const incidentSummary = consolidateIncidents(presentIncidents(view.incidentReport?.incidents?.rows ?? [],
    allIncidents, currentIncident, true).groups, currentIncident);
  const sensors = view.visualization?.sensors.filter(sensor => p?.sensor_controls?.supported.includes(sensor.modality)) ?? [];
  const recovery = sensors.filter(row => row.recovery === 'recovering' || row.health === 'recovering');
  const healthy = sensors.filter(row => row.health === 'healthy' && !recovery.includes(row));
  const failed = sensors.filter(row => ['unavailable', 'failed', 'invalid'].includes(row.health));
  const degraded = sensors.filter(row => ['degraded', 'stale'].includes(row.health));
  const unassessed = sensors.filter(row => row.health === 'unknown' && !recovery.includes(row));
  const pollP95 = page === 'diagnostics' ? percentile95(view.pollTimings) : undefined;
  const frameP95 = page === 'diagnostics' ? percentile95(frameTimings.current) : undefined;

  useLayoutEffect(() => { frameTimings.current = []; }, [r?.mission?.clock_id]);
  useLayoutEffect(() => {
    if (!view.visualization || document.visibilityState !== 'visible') return;
    const committed = performance.now();
    const frame = requestAnimationFrame(() => {
      if (document.visibilityState === 'visible') {
        frameTimings.current = [...frameTimings.current.slice(-119), performance.now() - committed];
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [page, view.visualization?.decision_timestamp_ns]);

  useEffect(() => {
    const changed = () => setPage(readPage());
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);
  useEffect(() => { session.setMediaVisible(page === 'overview'); }, [page]);

  function go(next: Page) {
    if (page === next) return;
    window.history.pushState(null, '', '#' + next);
    setPage(next);
    window.scrollTo(0, 0);
  }
  const detail = (next: Page, text: string) =>
    <button className="detail-link" onClick={() => go(next)}>{text}<ArrowUpRight /></button>;
  const map = (compact: boolean) => <SpatialPanel selected={selection} visual={view.visualization} report={view.mapReport}
    key={r?.mission?.clock_id ?? selection} current={view.assessment} history={view.mapHistory} scans={view.scanHistory}
    canControl={!blocked && !!source?.return_controls && !!r?.hasCurrent && !r.pending_return_control}
    pending={!!r?.pending_return_control} onReturn={request => session.send({ action: request ? 'request_return' : 'cancel_return' })}
    compact={compact} assessmentControl={assessAction} assessmentFeedback={view.assessmentFeedback} />;

  return <MissionContext.Provider value={{ view, selection, blocked }}>
    <FullscreenTracker.Provider value={trackFullscreen}>
    <Presentation.Provider value={preferences.current}>
      <a className="skip-link" href="#workspace-content" onClick={event => {
        event.preventDefault();
        document.getElementById('workspace-content')?.focus();
      }}>Skip to dashboard content</a>
      <div className={collapsed ? 'app-shell sidebar-collapsed' : 'app-shell'}>
        <aside className="app-sidebar">
          <div className="shell-brand"><span className="brand-icon"><Flame aria-hidden="true" /></span>
            <span className="sidebar-copy">Sense<span className="accent">Fusion</span></span>
            <button onClick={() => setCollapsed(value => !value)} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-expanded={!collapsed}>{collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}</button>
          </div>
          <nav aria-label="Mission intelligence">{pages.map(([id, label, Icon]) =>
            <button key={id} title={collapsed ? label : undefined} aria-label={label} aria-current={page === id ? 'page' : undefined}
              onClick={() => go(id)}><Icon aria-hidden="true" /><span className="sidebar-copy">{label}</span></button>)}</nav>
          <a className="fallback" href="/classic" title="Classic console"><ArrowUpRight aria-hidden="true" />
            <span className="sidebar-copy">Classic console</span></a>
        </aside>
        <div className="app-main">
          <header className="shell-header">
            <div className="mission-source-row">
              <div className="mission-source-group">
                <label>Mission source <select value={selection} disabled={!connected || live || Boolean(view.pending)}
                  onChange={event => setPreferred(event.target.value)}>
                  {!view.missions.length && <option value="">Awaiting mission catalog</option>}
                  {view.missions.map(mission => <option value={mission.id} key={mission.id}>{mission.label}</option>)}
                </select></label>
                {source && <span className="tag">{source.mode === 'synthetic' ? 'Simulation' : 'Recorded replay'}</span>}
                {loading && <span className="header-startup" role="status">
                  {view.startup?.stage ?? 'Contacting the mission owner'}
                  {view.startup ? ` · ${Math.floor(view.startup.elapsed_ms / 1000)} s` : ''}
                </span>}
              </div>
              <div className="header-status">
                {view.connection === 'offline' && <button type="button" onClick={() => session.send({ action: 'connect' })}>Reconnect</button>}
                <span className={'connection ' + view.connection}><span aria-hidden="true" />
                  {connected ? 'Connected' : view.connection === 'connecting' ? 'Connecting' : 'Disconnected'}</span>
              </div>
            </div>
          </header>
          <main id="workspace-content" className="workspace-content" tabIndex={-1}>
            <div className="page-heading"><div><h1>{pages.find(([id]) => id === page)?.[1]}</h1>
              <p>{source?.label ?? 'SenseFusion mission replay'} · {source?.mode === 'synthetic' ? 'Simulation' : 'Recorded replay'}</p></div>
              {page === 'overview' && <small>Local rescue intelligence prototype</small>}</div>
            <div className="notice workspace-status" role="status">
              {view.message ?? (view.queued ? 'Operator command queued.' : '')}
              {view.suspended && running && connected && !view.pending &&
                <button onClick={() => session.continuePolling()}>Continue processing</button>}
            </div>
            {r?.errors.map((error, index) => <p className="error" role="alert" key={index}>{error.stage} · {error.message}</p>)}
            {page === 'overview' && <div className="page-stack">
              <div className="overview-metrics">
                {[
                  ['Healthy', healthy.length, 'healthy'], ['Degraded', degraded.length, 'degraded'],
                  ['Failed or unavailable', failed.length, 'failed'], ['Recovering', recovery.length, 'recovering'],
                ].map(([title, value, state]) => <button key={title} className="overview-metric" onClick={() => go('sensors')} data-state={state}>
                  <span>{title}</span><strong>{sensors.length ? value : '—'}</strong><ArrowUpRight />
                </button>)}
              </div>
              <div className="overview-health-slot" aria-live="polite">
                <p className={failed.length ? 'notice' : 'intel-muted'}>{failed.length ? `Unavailable inputs · ${failed.map(row => row.modality.toUpperCase()).join(', ')}` : 'No unavailable inputs reported.'}</p>
                {unassessed.length > 0 && <p className="intel-muted">Health awaiting evidence for {unassessed.length} supported sensors.</p>}
              </div>
              {selection === 'fire' && live && <Cameras disabled={blocked} />}
              <div className="overview-grid">
                <div className="page-stack overview-map-column">
                  {source?.return_controls ? <>{map(true)}<div className="overview-feedback-slot">{feedback}</div>{detail('spatial', 'Open spatial workspace')}</>
                    : <Card title="Navigation and return"><p className="intel-body intel-muted">This replay has no compatible navigation stream.</p></Card>}
                </div>
                <div className="overview-summary-grid">
                  <Card title="Rescue assessment" action={detail('rescue', 'Open rescue view')}>
                    <div className="intel-body overview-incidents">
                      <p className="intel-muted">{view.incidentReport ? (currentIncident ? 'Current assessment' : 'Earlier assessment') +
                        ' · ' + (currentIncident ? 'published decision' : 'not a live verdict') : 'Awaiting assessment'}</p>
                      {incidentSummary.categories.slice(0, 4).map(category => <div key={category.title}>
                        <strong>{category.title}</strong><span>{currentIncident
                          ? `${category.current} current observed${category.inferred ? ` · ${category.inferred} inferred` : ''}`
                          : `${category.earlier} earlier reports`} · {category.tracks} track records</span>
                      </div>)}
                      {view.incidentReport?.incidents && view.incidentReport.incidents.total > view.incidentReport.incidents.rows.length && <p className="intel-muted">Showing the highest-ranked {view.incidentReport.incidents.rows.length} of {view.incidentReport.incidents.total} report entries. Open Rescue for more.</p>}
                      {incidentSummary.uncertain.length > 0 && <div><strong>Unknown information</strong>
                        <span>{incidentSummary.uncertain.length} report entries</span></div>}
                      <small className="intel-muted">Track records and reports are not verified physical entity counts.</small>
                    </div>
                  </Card>
                  <Card title="Inferred and missing information" action={detail('ai', 'Open AI view')}>
                    <div className="intel-body"><Reconstruction visual={view.visualization} compact /></div>
                  </Card>
                </div>
              </div>
            </div>}
            {page === 'sensors' && <div className="page-stack">
              <Card title="Sensor health and replay faults">
                <FaultPanel key={r?.mission?.clock_id ?? selection} playback={p} visual={view.visualization}
                  disabled={blocked || !live} feedback={view.sensorFeedback} details={modality => <SensorDetails modality={modality} visual={view.visualization} />}
                  onCommand={(operation, sensors) => {
                    if (!r?.mission || !p?.sensor_controls) return;
                    session.send({ action: 'sensor_override', command_id: crypto.randomUUID(), mission_id: r.mission.mission_id,
                      clock_id: r.mission.clock_id, expected_revision: p.sensor_controls.revision, operation, ...(sensors && { sensors }) });
                  }} />
              </Card>
              <SensorTrends visual={view.visualization} history={view.chartHistory} />
            </div>}
            {page === 'ai' && <div className="page-stack">
              <FusionOverview visual={view.visualization} onSensors={() => go('sensors')} />
              <Reconstruction visual={view.visualization} />
              <RecoveryFlow visual={view.visualization} />
              {detail('sensors', 'Open measurement and reconstruction trends')}
            </div>}
            {page === 'spatial' && <>{feedback}{map(false)}</>}
            {page === 'rescue' && <Card title="Rescue evidence" action={assessAction}>
              <div className="overview-feedback-slot">{feedback}</div>
              <IncidentPanel report={view.incidentReport} current={currentIncident} synthetic={source?.mode === 'synthetic'} />
            </Card>}
            {page === 'diagnostics' && <div className="page-stack">
              <Card title="Runtime and timing"><dl className="diagnostic-metrics intel-body">
                <div><dt>Published decisions</dt><dd>{r?.processed_ticks ?? '—'}</dd></div>
                <div><dt>Achieved playback</dt><dd>{p?.achieved_speed == null ? '—' : p.achieved_speed.toFixed(2) + '×'}</dd></div>
                <div><dt>Last release lag</dt><dd>{duration(p?.last_release_lag_ns)}</dd></div>
                <div><dt>Recent poll P95</dt><dd>{pollP95 === undefined ? '—' : pollP95.toFixed(1) + ' ms'}</dd></div>
                <div><dt>Next frame callback P95</dt><dd title="Delay from a visible React commit to the next animation frame callback">
                  {frameP95 === undefined ? '—' : `${frameP95.toFixed(1)} ms · ${frameTimings.current.length} samples`}</dd></div>
                <div><dt>Assessments</dt><dd>{p?.assessment_count ?? '—'} · {duration(p?.assessment_wall_ns)} total</dd></div>
                <div><dt>Startup</dt><dd>{view.startup ? view.startup.stage + ' · ' + view.startup.elapsed_ms + ' ms' : '—'}</dd></div>
                <div><dt>Clock</dt><dd>{r?.mission?.clock_id ?? '—'}</dd></div>
                <div><dt>Navigation mode</dt><dd>{nav?.mode ?? '—'}</dd></div>
              </dl></Card>
              <Card title="Operator actions"><div className="intel-body">{r?.mission && p?.sensor_controls
                ? <ActionHistory identity={r.mission} version={p.sensor_controls.history_version} />
                : <p className="intel-muted">Awaiting a mission run.</p>}</div></Card>
              <Card title="Technical evidence"><FusionPanel visual={view.visualization} />
                <details className="evidence-inspection"><summary>Inspect published decision JSON</summary>
                  <p className="intel-muted">Pause to load the exact decision, including detector and fusion provenance.</p>
                  <button disabled={blocked || !paused || !r?.hasCurrent} onClick={() => session.send({ action: 'inspect' })}>Load decision evidence</button>
                  {view.inspection && <><div>{view.inspection.timestamp} ns</div><pre>{JSON.stringify(view.inspection.data, null, 2)}</pre></>}
                </details>
              </Card>
            </div>}
          </main>
          <footer className="playback-dock" aria-label="Mission playback dock" inert={expandedCount > 0}>
            <MissionToolbar variant="dock" keyboard={expandedCount === 0} />
          </footer>
        </div>
      </div>
    </Presentation.Provider>
    </FullscreenTracker.Provider>
  </MissionContext.Provider>;
}
