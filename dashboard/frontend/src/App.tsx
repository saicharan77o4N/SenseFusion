import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { ReactNode } from 'react';
import type { IgniteMode, Modality, SensorOperation, Visualization } from './api.ts';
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
import { ImportMission } from './ImportMission';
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

function ObservationTimeline({ visual }: { visual: Visualization | null }) {
  const events = visual?.observationEvents ?? [];
  return <Card title="Recorded observation timeline">
    <div className="intel-body">
      <p className="intel-muted">Recent distinct camera observations, newest first. These events have no position in the simulated map.</p>
      {events.length === 0 && <p className="intel-muted">Awaiting eligible camera observations.</p>}
      {events.map(event => <details key={event.id}>
        <summary>{duration(event.timestamp)} · {event.kind.replaceAll('_', ' ')}</summary>
        <div>{event.sensor} · {event.detector} · {event.timestamp} ns</div>
        <div>{event.confidence === null ? 'Unscored camera evidence' : `Model confidence ${Math.round(event.confidence * 100)}%`}</div>
        {event.measurement && <div>Measurement {event.measurement}</div>}
        <small>Recorded camera evidence · unlocalized</small>
      </details>)}
    </div>
  </Card>;
}

function AdaptiveOverview({ visual }: { visual: Visualization | null }) {
  if (!visual) return <p className="intel-muted">Waiting for the first mission decision.</p>;
  const identified = visual.sensors.filter(sensor => sensor.source !== 'unavailable');
  const affected = identified.filter(sensor => ['unavailable', 'stale', 'degraded', 'failed', 'invalid'].includes(sensor.health));
  const remaining = identified.filter(sensor => sensor.eligibility === 'eligible' && (sensor.reliability ?? 0) > 0);
  const recovering = identified.filter(sensor => ['recovering', 'restored'].includes(sensor.recovery ?? ''));
  const nav = visual.navigation;
  const support = (modality: 'rgb' | 'thermal') => remaining.some(sensor => sensor.modality === modality)
    ? visual.fusion.flatMap(task => task.contributions).filter(evidence =>
        evidence.modality === modality && evidence.eligible && evidence.polarity === 'positive' && (evidence.weight ?? 0) > 0)
    : [];
  const rgb = support('rgb');
  const thermal = support('thermal');
  const lossLabels: Partial<Record<Modality, string>> = { gps: 'GPS signal lost', lidar: 'LiDAR scan unavailable', imu: 'Inertial data lost' };
  return <>
    {affected.map(sensor => <div key={sensor.modality}><strong>{
      sensor.health === 'unavailable' && lossLabels[sensor.modality] || `${sensor.modality.toUpperCase()} · ${sensor.health}`}</strong>{' '}
      <small>{sensor.reasons.slice(0, 2).map(reason => reason.replaceAll('_', ' ')).join(' · ')}</small></div>)}
    <p>Eligible inputs · {remaining.map(sensor => `${sensor.modality.toUpperCase()} ${sensor.reliability!.toFixed(2)}`).join(', ') || 'none reported'}</p>
    <p>{[rgb.length > 0 && (rgb.some(row => !row.cached) ? 'RGB perception active · observed' : 'Earlier RGB observations support this decision'),
      thermal.length > 0 && (thermal.some(row => !row.cached) ? 'Thermal-supported perception active · observed' : 'Earlier thermal observations support this decision')].filter(Boolean).join(' · ') ||
      'No eligible positive camera evidence on this decision.'}
      {!remaining.some(sensor => sensor.modality === 'rgb' || sensor.modality === 'thermal') && ' Current visual observations withheld.'}</p>
    <p>{nav?.position ? (nav.gpsStatus === 'lost_after_healthy' && nav.sources.includes('lidar')
      ? 'Alternative localization active · simulated LiDAR position estimate' : 'Position estimate available')
      : 'Position estimate withheld'}
      {nav?.position && ` · Position uncertainty ${nav.positionUncertainty == null ? 'unknown' : '±' + nav.positionUncertainty.toFixed(2) + ' m'}`}
      {nav && ` · Orientation uncertainty ${nav.orientationUncertainty == null ? 'unknown' : '±' + nav.orientationUncertainty.toFixed(2) + ' rad'}`}</p>
    {affected.some(sensor => sensor.modality === 'gps') && nav?.position && <small>Position estimate uses the current navigation frame. GPS measurements are unavailable.</small>}
    <Reconstruction visual={visual} compact />
    {recovering.map(sensor => <p key={sensor.modality}>{sensor.modality.toUpperCase()} · {sensor.recovery === 'restored' ? 'Recovery checks passed' : 'Sensor recovery in progress'}
      {' · '}{sensor.eligibility ?? 'eligibility unknown'}</p>)}
    {recovering.some(sensor => sensor.modality === 'rgb' || sensor.modality === 'thermal') &&
      <small>Camera recovery checks fresh delivery, signal quality and distinct samples. Thermal samples arrive about once per second.</small>}
    <small>Reliability and inference weights are heuristic scores. Camera footage and simulated navigation have separate provenance.</small>
  </>;
}

function Cameras({ disabled }: { disabled: boolean }) {
  const view = session.snapshot();
  const ignite = view.selected === 'ignite';
  const imported = view.selected?.startsWith('import_');
  const p = view.playback;
  const seeking = view.pending === 'seek';
  const [overlays, setOverlays] = usePresentation('camera-overlays', true);
  const [contained, setContained] = usePresentation('camera-fit', true);
  const fit = <button aria-pressed={contained} onClick={() => setContained(value => !value)}>Fit to screen</button>;
  const overlay = <label className="toggle-label"><input type="checkbox" checked={overlays}
    onChange={event => setOverlays(event.target.checked)} /> Detection overlays</label>;
  const analyzedTools = <>{fit}{overlay}</>;
  return <VisualizationFrame title="Camera pair" className="camera-pair" tools={<>
    {!ignite && !imported && <select aria-label="Footage mode" value={view.evidenceVideo ? 'evidence' : 'raw'} disabled={disabled}
      onChange={event => session.setEvidenceVideo(event.target.value === 'evidence')}>
      <option value="raw">Native raw preview</option>
      <option value="evidence">Analyzed frames</option>
    </select>}
    {ignite || imported || view.evidenceVideo ? analyzedTools : fit}
  </>}>
    {!ignite && !imported && p && active(p) && !view.evidenceVideo && p.runtime.recording_alignment && p.runtime.mission
      ? <NativeVideoPair key={p.runtime.mission.clock_id} playback={p} suspended={view.suspended} contained={contained} fitControl={fit} />
    : <><p className="source-note">{ignite ? 'Recorded perception · Footage-aligned navigation scenario' : 'Analyzed frames are bound to the published frame identity and source time.'}</p>
        <div className="camera-grid">
          {(['rgb', 'thermal'] as const).filter(name => !imported || name === 'rgb').map(name => <CameraPanel key={name} name={name} cameras={seeking ? null : view.cameras} recorded
            overlays={overlays} contained={contained} expandedTools={analyzedTools} ignite={ignite}
            returning={['accepted', 'executing'].includes(view.visualization?.returnExecution?.state ?? '')}
            referenceReturn={view.visualization?.referenceJourney?.state === 'playing'}
            sensor={seeking ? undefined : view.visualization?.sensors.find(row => row.modality === name)}
            nativeSpeed={!seeking && p?.runtime.state === 'running' && !view.suspended && view.connection === 'online'
              ? p.requested_speed ?? 1 : undefined}
            injected={p?.sensor_controls?.effective.includes(name)} />)}
        </div></>}
  </VisualizationFrame>;
}

export default function App() {
  const view = useSyncExternalStore(session.subscribe, session.snapshot);
  const [page, setPage] = useState<Page>(readPage);
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 1200);
  const [preferred, setPreferred] = useState<string | null>(null);
  const [modePreference, setModePreference] = useState<IgniteMode | null>(null);
  const [expandedCount, setExpandedCount] = useState(0);
  const trackFullscreen = useCallback((delta: number) => setExpandedCount(count => Math.max(0, count + delta)), []);
  const preferences = useRef(new Map<string, unknown>());
  const frameTimings = useRef<number[]>([]);
  const p = view.playback;
  const r = p?.runtime;
  const igniteSecond = Number(r?.elapsed_ns ?? 0) / 1e9;
  const running = r?.state === 'running';
  const live = active(p);
  const paused = r?.state === 'paused';
  const connected = view.connection === 'online';
  const selection = (live ? view.selected : preferred ?? view.selected) ??
    (view.missions.some(row => row.id === 'ignite') ? 'ignite' : view.missions[0]?.id ?? '');
  const igniteMode = (live ? view.igniteMode : modePreference ?? view.igniteMode) ?? 'interactive';
  const source = view.missions.find(mission => mission.id === selection);
  const automatic = ['poll', 'assess', 'refresh_cameras'].includes(view.pending ?? '');
  const blocked = !connected || Boolean(view.pending && (!automatic || view.queued));
  const loading = view.pending === 'start' || view.pending === 'restart' ||
    (view.pending === 'connect' && view.startup?.state === 'loading');
  const assessBusy = view.assessmentFeedback?.state === 'pending' || view.pending === 'assess';
  const assessAction = <button disabled={blocked || assessBusy || !r?.hasCurrent || !!r.pending_return_control}
    onClick={() => session.send({ action: 'assess', force: true })}>{assessBusy ? 'Assessing…' : 'Assess current situation'}</button>;
  const feedback = view.assessmentFeedback && <p className={'assessment-feedback ' + view.assessmentFeedback.state}
    role={view.assessmentFeedback.state === 'error' ? 'alert' : 'status'}>{view.assessmentFeedback.message}</p>;
  const nav = view.visualization?.navigation;
  const currentIncident = !!view.incidentReport && view.incidentReport === view.assessment;
  const incidentSummary = consolidateIncidents(presentIncidents(view.incidentReport?.incidents?.rows ?? [],
    allIncidents, currentIncident, true).groups, currentIncident);
  const sensors = view.visualization?.sensors.filter(sensor => p?.sensor_controls?.supported.includes(sensor.modality)) ?? [];
  const recovery = sensors.filter(row => row.recovery === 'recovering' || row.health === 'recovering');
  const healthy = sensors.filter(row => row.health === 'healthy' && !recovery.includes(row));
  const failed = sensors.filter(row => ['unavailable', 'failed', 'invalid'].includes(row.health) ||
    (row.delivery === 'unavailable' && !row.reasons.includes('waiting_for_first_measurement')));
  const degraded = sensors.filter(row => ['degraded', 'stale'].includes(row.health));
  const unassessed = sensors.filter(row => row.health === 'unknown' && !recovery.includes(row) && !failed.includes(row));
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
    key={selection} current={view.assessment} history={view.mapHistory} scans={view.scanHistory}
    canControl={!blocked && !!source?.return_controls && !!r?.hasCurrent && !r.pending_return_control}
    pending={!!r?.pending_return_control} onReturn={request => session.send({ action: request ? 'request_return' : 'cancel_return' })}
    compact={compact} assessmentControl={assessAction} assessmentFeedback={view.assessmentFeedback} />;

  const sendFault = (operation: SensorOperation, modalities?: Modality[]) => {
    if (!r?.mission || !p?.sensor_controls) return;
    session.send({ action: 'sensor_override', command_id: crypto.randomUUID(), mission_id: r.mission.mission_id,
      clock_id: r.mission.clock_id, expected_revision: p.sensor_controls.revision, operation,
      ...(modalities && { sensors: modalities }) });
  };

  return <MissionContext.Provider value={{ view, selection, blocked, igniteMode }}>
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
                <ImportMission disabled={!connected || live || Boolean(view.pending)} onCreated={setPreferred} />
                {selection === 'ignite' && <label>Demo mode <select value={igniteMode} disabled={!connected || live || Boolean(view.pending)}
                  onChange={event => setModePreference(event.target.value === 'automated' ? 'automated' : 'interactive')}>
                  <option value="interactive">Interactive</option><option value="automated">Automated Demo</option>
                </select></label>}
                {source && source.mode !== 'hybrid' && <span className="tag">{source.mode === 'synthetic' ? 'Simulation' : 'Recorded replay'}</span>}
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
              <p>{source?.label ?? 'SenseFusion mission replay'} · {source?.mode === 'hybrid' ? 'Recorded perception · Footage-aligned navigation scenario' : source?.mode === 'synthetic' ? 'Simulation' : 'Recorded replay'}</p></div>
              {page === 'overview' && <small>Local rescue intelligence prototype</small>}</div>
            <div className="notice workspace-status" role="status">
              {view.message ?? (view.queued ? 'Operator command queued.' : '')}
              {view.suspended && running && connected && !view.pending &&
                <button onClick={() => session.continuePolling()}>Continue processing</button>}
            </div>
            {selection === 'ignite' && view.selected === 'ignite' && (r?.hasCurrent || r?.state === 'completed') && <p className="source-note">{
              igniteSecond >= 75 ? [nav?.returnRequested && 'EMERGENCY RETURN REQUESTED',
                nav?.gpsStatus === 'lost_after_healthy' && 'GPS SIGNAL LOST',
                nav?.gpsStatus === 'lost_after_healthy' && nav.position && nav.sources.includes('lidar') && 'ALTERNATIVE LOCALIZATION ACTIVE',
                view.visualization?.return_verdict === 'no_eligible_route' ? 'Autonomous return blocked' : view.visualization?.returnExecution?.state,
                view.visualization?.referenceJourney?.state === 'playing' && 'Reference return playback']
                .filter(Boolean).join(' · ') || 'Recording complete' :
              view.igniteMode !== 'automated' ? 'Interactive · operator controls sensor outages' :
              igniteSecond >= 65 ? 'Historical return assessment' :
              igniteSecond >= 60 ? 'GPS restoration' :
              igniteSecond >= 48 ? 'LiDAR restoration and continuity checks' :
              igniteSecond >= 40 ? 'GPS and LiDAR outage' :
              igniteSecond >= 36 ? 'Thermal restoration' :
              igniteSecond >= 30 ? 'RGB restoration' :
              igniteSecond >= 28 ? 'Dual camera and GPS outage' :
              igniteSecond >= 27 ? 'RGB and GPS outage' :
              igniteSecond >= 15 ? 'RGB outage' : 'Initial sensor operation'
            }</p>}
            {r?.errors.map((error, index) => <p className="error" role="alert" key={index}>{error.stage} · {error.message}</p>)}
            {page === 'overview' && <div className="page-stack">
              {selection === 'ignite' ? <Card title="Sensor failure controls">
                <FaultPanel compact playback={view.selected === 'ignite' ? p : null} visual={view.visualization}
                  disabled={blocked || !live} feedback={view.sensorFeedback} onCommand={sendFault} />
              </Card> : <><div className="overview-metrics">
                {[
                  ['Healthy', healthy.length, 'healthy'], ['Degraded', degraded.length, 'degraded'],
                  ['Failed or unavailable', failed.length, 'failed'], ['Recovering', recovery.length, 'recovering'],
                ].map(([title, value, state]) => <button key={title} className="overview-metric" onClick={() => go('sensors')} data-state={state}>
                  <span>{title}</span><strong>{sensors.length ? value : '—'}</strong><ArrowUpRight />
                </button>)}
              </div>
              </>}
              <div className="overview-health-slot" aria-live="polite">
                <p className={failed.length ? 'notice' : 'intel-muted'}>{failed.length ? `Unavailable inputs · ${failed.map(row => row.modality.toUpperCase()).join(', ')}` : 'No unavailable inputs reported.'}</p>
                {unassessed.length > 0 && <p className="intel-muted">Health awaiting evidence for {unassessed.length} supported sensors.</p>}
              </div>
              {((selection === 'fire' || selection === 'ignite' || selection.startsWith('import_')) && live ||
                (selection === 'ignite' && view.selected === 'ignite' && r?.state === 'completed')) && <Cameras disabled={blocked} />}
              <div className="overview-grid">
                <div className="page-stack overview-map-column">
                  {source?.return_controls ? <>{map(true)}<div className="overview-feedback-slot">{feedback}</div>{detail('spatial', 'Open spatial workspace')}</>
                    : <Card title="Navigation and return"><p className="intel-body intel-muted">This replay has no compatible navigation stream.</p></Card>}
                </div>
                <div className={selection === 'ignite' ? 'page-stack' : 'overview-summary-grid'}>
                  {selection !== 'ignite' &&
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
                  </Card>}
                  <Card title={selection === 'ignite' ? 'Adaptive intelligence' : 'Inferred and missing information'} action={detail('ai', 'Open AI view')}>
                    <div className="intel-body">{selection === 'ignite'
                      ? <AdaptiveOverview visual={view.selected === 'ignite' ? view.visualization : null} />
                      : <Reconstruction visual={view.visualization} compact />}</div>
                  </Card>
                </div>
              </div>
            </div>}
            {page === 'sensors' && <div className="page-stack">
              <Card title="Sensor health and replay faults">
                <FaultPanel key={r?.mission?.clock_id ?? selection} playback={p} visual={view.visualization}
                  disabled={blocked || !live} feedback={view.sensorFeedback} details={modality => <SensorDetails modality={modality} visual={view.visualization} />}
                  onCommand={sendFault} />
              </Card>
              <SensorTrends visual={view.visualization} history={view.chartHistory} />
            </div>}
            {page === 'ai' && <div className="page-stack">
              <FusionOverview visual={view.visualization} onSensors={() => go('sensors')} />
              <Reconstruction visual={view.visualization} />
              <RecoveryFlow visual={view.visualization} />
              {detail('sensors', 'Open measurement and reconstruction trends')}
            </div>}
            {page === 'spatial' && <>{feedback}{map(false)}{selection === 'ignite' && <ObservationTimeline visual={view.visualization} />}</>}
            {page === 'rescue' && <><Card title="Rescue evidence" action={assessAction}>
              <div className="overview-feedback-slot">{feedback}</div>
              <IncidentPanel report={view.incidentReport} current={currentIncident} synthetic={source?.mode === 'synthetic'}
                origin={r?.last_timestamp_ns != null && r.elapsed_ns != null ? BigInt(r.last_timestamp_ns) - BigInt(r.elapsed_ns) : 0n} />
            </Card>{selection === 'ignite' && <ObservationTimeline visual={view.visualization} />}</>}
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
                {selection === 'ignite' && <>
                  <div><dt>Recorded inputs</dt><dd>IGNITE Flight 0001 · RGB 30 fps · 75 source TIFFs</dd></div>
                  <div><dt>Camera analysis</dt><dd>YOLO11n person · FireWatch fire and smoke · radiometric hotspots</dd></div>
                  <div><dt>Precomputed RGB inference</dt><dd>{view.visualization?.inferenceCacheHits
                    ? `${view.visualization.inferenceCacheHits.person} person passes · ${view.visualization.inferenceCacheHits.fire} fire/smoke passes` : 'Awaiting evidence'}</dd></div>
                  <div><dt>Simulated inputs</dt><dd>LiDAR 10 Hz · IMU 100 Hz · GPS 5 Hz</dd></div>
                  <div><dt>Alignment</dt><dd>Manifest time alignment · independent simulated scene</dd></div>
                  <div><dt>Image motion</dt><dd>{view.visualization?.imageMotion?.state.replaceAll('_', ' ') ?? 'Unavailable'}
                    {view.visualization?.imageMotion?.inlierFraction != null && ` · ${view.visualization.imageMotion.inlierFraction.toFixed(2)} inlier fraction`}
                    {' · experimental optical-flow diagnostic'}</dd></div>
                </>}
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
