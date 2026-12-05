import { Component, lazy, Suspense, useCallback, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { Map2D } from './Map2D';
import type { Assessment, Visualization } from './api.ts';
import { duration } from './api.ts';
import { cloudWithheldReason, historySegments, mayKeepScan, routePresentation, sameFrame } from './spatial.ts';
import type { ScanHistory, SpatialHistory, Vec3 } from './spatial.ts';
import type { SceneLine, SpatialScene, MapAppearance } from './spatialScene.ts';
import { defaultMapAppearance } from './spatialScene.ts';
import { usePresentation } from './presentation.ts';
import { spatialVerdictBadge } from './missionControls.ts';
import { VisualizationFrame } from './VisualizationFrame';

const Map3D = lazy(() => import('./Map3D'));
const routeColors = { blocked: '#fa8177', hazardous: '#ffb061', provisionally_clear: '#8bdbad', unknown: '#f4c57c' };
const layerDefaults = { cloud: true, trajectory: true, routes: true, hits: false, rays: false, incidents: true };
const layerLabels = { cloud: 'LiDAR returns', trajectory: 'Trajectory', routes: 'Return candidates',
  hits: 'Obstacle hits', rays: 'Sampled rays', incidents: 'Localized incidents' };
const label = (value: string) => value.replaceAll('_', ' ');

function Caveat({ children }: { children: ReactNode }) {
  return <p className="spatial-caveat">{children}</p>;
}

class RenderBoundary extends Component<{ children: ReactNode; onFailure(): void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { this.props.onFailure(); }
  render() { return this.state.failed ? null : this.props.children; }
}

export function SpatialPanel({ visual, report, current, history, scans, selected, canControl, onReturn, pending,
  compact = false, assessmentControl, assessmentFeedback }: {
  visual: Visualization | null; report: Assessment | null; current: Assessment | null; history: SpatialHistory | null;
  scans: ScanHistory | null;
  selected: string; canControl: boolean; onReturn(request: boolean): void; pending: boolean;
  compact?: boolean;
  assessmentControl?: ReactNode;
  assessmentFeedback?: { state: 'pending' | 'error' | 'success'; message: string } | null;
}) {
  const [preference, setView] = usePresentation<'2d' | '3d'>('map-mode', '2d');
  const [source, setSource] = usePresentation<'estimated' | 'local' | 'scenario'>('map-source', 'estimated');
  const [layers, setLayers] = usePresentation('map-layers', layerDefaults);
  const [accumulate, setAccumulate] = usePresentation('map-accumulate', false);
  const [appearance, setAppearance] = usePresentation<MapAppearance>('map-appearance', defaultMapAppearance);
  const [overviewMode, setOverviewMode] = usePresentation<'2d' | '3d'>('overview-map-mode', '2d');
  const view = compact ? overviewMode : preference;
  const changeView = compact ? setOverviewMode : setView;
  const [webglError, setWebglError] = useState(false);
  const fallback = useCallback(() => { setWebglError(true); changeView('2d'); }, [changeView]);
  const nav = visual?.navigation;
  const now = visual?.decision_timestamp_ns;
  const spatial = report?.spatial;
  const assessment = current?.spatial;
  const liveRef = nav?.reference ?? null;
  const hasPose = !!nav?.position && nav.positionTimestamp === now;
  const cloud = spatial?.cloud;
  const eligibleCloud = !!(now && nav && cloud && report &&
    mayKeepScan(report.timestamp_ns, now, nav, cloud.reference, cloud.local));
  const scenario = selected === 'demo' ? spatial?.scenario : null;
  const frameCompatible = !!assessment && sameFrame(assessment.reference, liveRef) && hasPose;
  const incidentRows = current?.incidents?.rows ?? [];
  const currentMarkers = useMemo(() => {
    if (!frameCompatible || !nav?.orientation) return [];
    return incidentRows.filter(row => {
      const location = row.location;
      return location && row.state === 'active' && location.timestamp === now && sameFrame(liveRef, {
        frame: location.coordinate_frame, origin: location.position_origin, segment: location.segment });
    });
  }, [frameCompatible, nav?.orientation, incidentRows, liveRef, now]);
  const displayedSource = compact || (source === 'scenario' && selected !== 'demo') ? 'estimated' : source;
  const scene = useMemo((): SpatialScene => {
    const output: SpatialScene = { clouds: [], lines: [], markers: [], boxes: [] };
    if (displayedSource === 'scenario') return { ...output, boxes: scenario?.boxes ?? [] };
    if (displayedSource === 'local') {
      if (cloud?.local && eligibleCloud && layers.cloud) output.clouds.push({ points: cloud.points, color: '#b5e0f4', size: .062 });
      return output;
    }
    if (layers.cloud) {
      const historic = !compact && accumulate ?
        scans?.scans.filter(sample => sample.id !== cloud?.id || !eligibleCloud).flatMap(sample => sample.points) : null;
      if (historic?.length) output.clouds.push({ points: historic, color: '#5e819d', size: .042 });
      if (eligibleCloud && cloud && !cloud.local) output.clouds.push({ points: cloud.points, color: '#b5e0f4', size: .062 });
    }
    if (layers.trajectory) {
      output.lines.push(...historySegments(history, liveRef).map(line =>
        ({ a: line.a, b: line.b, dashed: line.predicted, color: '#73dddf' })));
      if (frameCompatible && assessment) {
        const indexed = new Map(assessment.trajectory.map(point => [point.id, point]));
        for (const point of assessment.trajectory) {
          const previous = point.previous === null ? null : indexed.get(point.previous);
          if (previous && BigInt(previous.timestamp) <= BigInt(point.timestamp)) {
            output.lines.push({ a: previous.position, b: point.position, color: '#559f9e',
              dashed: point.kind === 'predicted' || previous.kind === 'predicted' });
          }
        }
      }
    }
    if (hasPose && nav?.position) {
      const position = nav.position;
      output.markers.push({ at: position, radius: .27, color: '#94ffca', label: selected === 'demo' ? 'Drone' : 'Platform' });
      if (nav.positionUncertainty != null && nav.positionUncertainty > 0)
        output.markers.push({ at: position, radius: nav.positionUncertainty, color: '#78af9d' });
      const rotation = nav.orientation;
      if (rotation) output.lines.push({ a: position,
        b: position.map((v, axis) => v + rotation[axis][0] * 1.15) as Vec3, color: '#b1ffdf' });
    }
    if (assessment && frameCompatible) {
      for (const route of layers.routes ? assessment.routes : []) {
        for (let i = 1; i < route.points.length; i++) output.lines.push({ a: route.points[i - 1], b: route.points[i],
          color: routeColors[route.status as keyof typeof routeColors], dashed: true });
      }
      const c = assessment.coverage;
      if (c) {
        const add = (cells: Vec3[], color: string) => output.clouds.push({
          points: cells.map(cell => c.origin.map((value, axis) => value + cell[axis] * c.size) as Vec3),
          color, size: .13 });
        if (layers.hits) add(c.hits, '#f28b80');
        if (layers.rays) add(c.supported, '#b5a7ff');
      }
      if (layers.incidents) {
        for (const region of assessment.zones) output.markers.push({ at: region.center, radius: region.radius, color: '#f58f76' });
        for (const row of currentMarkers) {
          const location = row.location!;
          const at = location.position as Vec3;
          output.markers.push({ at, radius: .2, color: row.kind === 'person' ? '#ffe18a' : '#ff976d', label: label(row.kind) });
          if (location.uncertainty > 0) output.markers.push({ at, radius: location.uncertainty, color: '#b59a68' });
        }
      }
    }
    return output;
  }, [displayedSource, scenario, eligibleCloud, cloud, layers, history, liveRef, hasPose, nav, selected, scans, compact, accumulate,
    assessment, frameCompatible, currentMarkers]);

  if (selected === 'fire') return <p className="spatial-empty">Recorded fire footage has no compatible navigation stream.</p>;
  const route = routePresentation(assessment, pending);
  const verdict = spatialVerdictBadge(assessment, pending);
  const cloudReason = nav && displayedSource === 'estimated' && layers.cloud
    ? cloudWithheldReason(nav, cloud, eligibleCloud, !!assessment) : null;
  const incidentReason = nav && displayedSource === 'estimated' && layers.incidents && !currentMarkers.length
    ? !nav.orientation ? 'Incident markers withheld · current frame-compatible orientation unavailable.'
      : !assessment ? 'Incident markers awaiting a current assessment.'
        : !frameCompatible ? 'Incident markers withheld · assessment frame, origin or segment differs from the current pose.'
          : 'No active localized incident at this decision time in this frame. See Rescue incidents for earlier or unlocalized evidence.'
    : null;
  const frame = displayedSource === 'scenario' && scenario ? `${scenario.frame} · ${scenario.origin} · start reference`
    : displayedSource === 'local' ? cloud?.local && eligibleCloud ? `${cloud.reference.frame} · ${cloud.reference.origin} · sensor local` : 'Sensor-local frame unavailable'
      : displayedSource === 'estimated' && liveRef ? `${liveRef.frame} · ${liveRef.origin}${liveRef.segment === null ? '' : ` · segment ${liveRef.segment}`}`
        : 'Coordinate frame unavailable';
  const select3D = () => {
    if (!('WebGL2RenderingContext' in window)) setWebglError(true);
    else { setWebglError(false); changeView('3d'); }
  };
  return <VisualizationFrame title={compact ? 'Mission map' : 'Spatial workspace'} className={compact ? 'overview-map' : 'map-workspace'} tools={assessmentControl}>
  <div className="spatial-body">
    <div className="spatial-toolbar">
      <div className="map-controls" role="group" aria-label="Spatial view">
        <button aria-pressed={view === '2d'} onClick={() => changeView('2d')}>2D top-down</button>
        <button aria-pressed={view === '3d'} onClick={select3D}>3D orbit</button>
      </div>
      {!compact && <select aria-label="Coordinate layer" value={displayedSource} onChange={event => setSource(event.target.value as typeof source)}>
        <option value="estimated">Estimated map</option>
        <option value="local" disabled={displayedSource !== 'local' && !(eligibleCloud && cloud?.local)}>Sensor-local scan</option>
        {selected === 'demo' && <option value="scenario" disabled={displayedSource !== 'scenario' && !scenario}>Simulation scenario reference</option>}
      </select>}
      <span className="intel-muted">{frame} · metres</span>
    </div>
    <div className="spatial-evidence-slot">
      {cloudReason && <p className="intel-muted">{cloudReason}</p>}
      {incidentReason && <p className="intel-muted">{incidentReason}</p>}
      {webglError && <Caveat>WebGL unavailable. The 2D map remains available.</Caveat>}
      {displayedSource === 'scenario' && <Caveat>{scenario ? 'Configured facility at mission start. This is a separate reference view.' : 'Facility reference awaiting a published assessment.'}</Caveat>}
      {displayedSource === 'local' && <Caveat>{eligibleCloud && cloud?.local ? 'LiDAR returns in sensor coordinates.' : 'No eligible sensor-local scan at this decision.'}</Caveat>}
      {displayedSource === 'estimated' && !hasPose && <Caveat>{nav?.position ? 'Retained position withheld from the current map marker.' : 'Current position unavailable.'}</Caveat>}
      {hasPose && displayedSource === 'estimated' && !cloudReason && !incidentReason && <p className="intel-muted">Map layers follow the published evidence.</p>}
    </div>
    <div className="spatial-visual">
      {view === '2d' ? <>
        <Map2D scene={scene} appearance={appearance} key={displayedSource} />
        <span className="spatial-hint intel-muted">Drag to pan · Scroll to zoom · +X right, +Y up</span>
      </> : <>
        <RenderBoundary onFailure={fallback}><Suspense fallback={<p className="spatial-empty">Loading 3D renderer…</p>}>
          <Map3D scene={scene} appearance={appearance} key={displayedSource} onFailure={fallback} />
        </Suspense></RenderBoundary>
        <span className="spatial-hint intel-muted">Orbit by dragging · Scroll to zoom · Right-drag to pan · X red, Y green, Z blue</span>
      </>}
      <div className="spatial-scan-slot intel-muted">{eligibleCloud && cloud && displayedSource !== 'scenario' && (!cloud.local || displayedSource === 'local') ?
        <>{cloud.points.length.toLocaleString()} of {cloud.total.toLocaleString()} returns · {cloud.sensor} · {cloud.time} ns
          {cloud.time !== now ? ` · earlier scan (${duration(String(BigInt(now!) - BigInt(cloud.time)))})` : ' · current scan'}</> : 'No compatible scan displayed.'}</div>
    </div>
    {!compact && displayedSource !== 'scenario' && <div className="layer-controls" aria-label="Visible layers">
      {Object.entries(layerLabels).map(([id, name]) => {
        const key = id as keyof typeof layers;
        return <label key={key}><input type="checkbox" checked={layers[key]} onChange={event => setLayers(v => ({ ...v, [key]: event.target.checked }))} />{name}</label>;
      })}
      {displayedSource === 'estimated' && <label><input type="checkbox" checked={accumulate}
        onChange={event => setAccumulate(event.target.checked)} /> Recent compatible scans</label>}
    </div>}
    <details className="map-appearance"><summary>Map appearance</summary>
      <div className="appearance-controls">
        <label>Point size <input type="range" min="1" max="5" step="0.2" value={appearance.pointSize}
          onChange={event => setAppearance(value => ({ ...value, pointSize: Number(event.target.value) }))} />
          <output>{appearance.pointSize.toFixed(1)} px</output></label>
        <label>Point opacity <input type="range" min="0.3" max="1" step="0.05" value={appearance.opacity}
          onChange={event => setAppearance(value => ({ ...value, opacity: Number(event.target.value) }))} />
          <output>{Math.round(appearance.opacity * 100)}%</output></label>
        <label><input type="checkbox" checked={appearance.grid} onChange={event => setAppearance(value => ({ ...value, grid: event.target.checked }))} /> Floor grid</label>
        <button type="button" onClick={() => setAppearance(defaultMapAppearance)}>Reset appearance</button>
      </div>
      <small className="intel-muted">Display only. Does not change measurements, pose uncertainty or route validation.</small>
    </details>
    <div className="spatial-status">
      <div><strong>{selected === 'demo' ? 'Simulated drone' : 'Recorded handheld platform'}</strong>
        <span>{nav ? label(nav.mode) : 'Awaiting navigation'} · {nav?.sources.length ? nav.sources.map(source => source.toUpperCase()).join(' + ') : 'No active navigation source'}</span>
        <span>Position {hasPose && nav ? label(nav.positionKind) : 'unavailable'}{hasPose && nav?.positionUncertainty != null ? ` · ±${nav.positionUncertainty.toFixed(2)} m` : ''}
          {' · '}Orientation {nav?.orientationAvailable ? nav.orientation ? 'shown' : 'in a separate frame' : 'unavailable'}
          {nav?.orientationUncertainty != null ? ` · ±${nav.orientationUncertainty.toFixed(2)} rad` : ''}</span>
      </div>
      <div><strong>GPS {nav ? label(nav.gpsStatus) : 'awaiting evidence'}</strong>
        {selected === 'navigation' && <span>Reference-derived simulated GPS · recorded LiDAR and IMU</span>}
        {selected === 'navigation_extended' && <span>No GPS stream · recorded LiDAR and IMU</span>}
        <span>Return {nav?.returnRequested ? `requested · ${label(nav.returnTrigger ?? 'operator')}` : nav ? 'inactive' : 'awaiting evidence'}</span>
        <button disabled={!canControl || !nav} onClick={() => onReturn(!nav?.returnRequested)}>{nav?.returnRequested ? 'Cancel return request' : 'Request historical return'}</button>
      </div>
      <div className="route-assessment-card">
        <div className="route-assessment-header">
          <strong>Route assessment</strong>
          <span className={`tag route-verdict ${verdict.tone}`}>{verdict.label}</span>
        </div>
        <span>{route.summary}</span>
        {assessment?.routes.map(route => <span key={route.name} style={{ color: routeColors[route.status as keyof typeof routeColors] }}>
          {label(route.name)} · {label(route.kind)} · {label(route.status)}{route.distance === null ? '' : ` · ${route.distance.toFixed(1)} m`}
          {route.truncated ? ' · map clipped' : ''}{route.reasons.length ? ` · ${label(route.reasons[0])}` : ''}</span>)}
        {route.alternative && <span>{route.alternative}{assessment?.alternative?.reasons.length
          ? ` · ${label(assessment.alternative.reasons[0])}` : ''}</span>}
        <div className="route-assessment-actions">
          {assessmentControl}
          {assessmentFeedback && <span className={`route-assess-note ${assessmentFeedback.state}`}>{assessmentFeedback.message}</span>}
        </div>
      </div>
    </div>
    <p className="intel-muted">Bright points show a published scan. Muted points show recent compatible returns for display. Solid cyan marks estimated tracks. Dashed cyan marks predicted links. Current route assessments use their own eligible evidence.</p>
  </div></VisualizationFrame>;
}
