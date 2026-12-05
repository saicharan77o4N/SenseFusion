import { Component, lazy, Suspense, useCallback, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { Map2D } from './Map2D';
import type { Assessment, Visualization } from './api.ts';
import { duration } from './api.ts';
import { cloudWithheldReason, historySegments, mayKeepScan, routePresentation, sameFrame } from './spatial.ts';
import type { SpatialHistory, Vec3 } from './spatial.ts';
import { sceneBounds } from './spatialScene.ts';
import type { SceneLine, SpatialScene } from './spatialScene.ts';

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

function View3D({ scene, reset, onFailure }: { scene: SpatialScene; reset: number; onFailure(): void }) {
  const [initial] = useState(() => sceneBounds(scene));
  return <RenderBoundary onFailure={onFailure}>
    <Suspense fallback={<p className="spatial-empty">Loading 3D renderer…</p>}>
      <Map3D scene={scene} initial={initial} key={reset} onFailure={onFailure} />
    </Suspense>
  </RenderBoundary>;
}

export function SpatialPanel({ visual, report, current, history, selected, canControl, onReturn, pending }: {
  visual: Visualization | null; report: Assessment | null; current: Assessment | null; history: SpatialHistory | null;
  selected: string; canControl: boolean; onReturn(request: boolean): void; pending: boolean;
}) {
  const [view, setView] = useState<'2d' | '3d'>('2d');
  const [source, setSource] = useState<'estimated' | 'local' | 'scenario'>('estimated');
  const [layers, setLayers] = useState(layerDefaults);
  const [reset, setReset] = useState(0);
  const [webglError, setWebglError] = useState(false);
  const fallback = useCallback(() => { setWebglError(true); setView('2d'); }, []);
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
  const displayedSource = source === 'scenario' && scenario ? 'scenario'
    : source === 'local' && cloud?.local && eligibleCloud ? 'local' : 'estimated';
  const scene = useMemo((): SpatialScene => {
    const output: SpatialScene = { clouds: [], lines: [], markers: [], boxes: [] };
    if (displayedSource === 'scenario') return { ...output, boxes: scenario?.boxes ?? [] };
    if (displayedSource === 'local') {
      if (cloud && layers.cloud) output.clouds.push({ points: cloud.points, color: '#91b4c4', size: .045 });
      return output;
    }
    if (eligibleCloud && cloud && !cloud.local && layers.cloud)
      output.clouds.push({ points: cloud.points, color: '#91b4c4', size: .045 });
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
      output.markers.push({ at: position, radius: .18, color: '#8ff4cf', label: selected === 'demo' ? 'Drone' : 'Platform' });
      if (nav.positionUncertainty != null && nav.positionUncertainty > 0)
        output.markers.push({ at: position, radius: nav.positionUncertainty, color: '#597f74' });
      const rotation = nav.orientation;
      if (rotation) output.lines.push({ a: position,
        b: position.map((v, axis) => v + rotation[axis][0] * .8) as Vec3, color: '#b1ffdf' });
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
  }, [displayedSource, scenario, eligibleCloud, cloud, layers, history, liveRef, hasPose, nav, selected,
    assessment, frameCompatible, currentMarkers]);

  if (selected === 'fire') return <p className="spatial-empty">Recorded fire footage has no compatible navigation stream.</p>;
  if (!nav) return <p className="spatial-empty">Awaiting a published navigation decision.</p>;
  const route = routePresentation(assessment, pending);
  const cloudReason = displayedSource === 'estimated' && layers.cloud
    ? cloudWithheldReason(nav, cloud, eligibleCloud, !!assessment) : null;
  const incidentReason = displayedSource === 'estimated' && layers.incidents && !currentMarkers.length
    ? !nav.orientation ? 'Incident markers withheld · current frame-compatible orientation unavailable.'
      : !assessment ? 'Incident markers awaiting a current assessment.'
        : !frameCompatible ? 'Incident markers withheld · assessment frame, origin or segment differs from the current pose.'
          : 'No active localized incident at this decision time in this frame. See Rescue incidents for earlier or unlocalized evidence.'
    : null;
  const frame = displayedSource === 'scenario' && scenario ? `${scenario.frame} · ${scenario.origin} · start reference`
    : displayedSource === 'local' && cloud ? `${cloud.reference.frame} · ${cloud.reference.origin} · sensor local`
      : liveRef ? `${liveRef.frame} · ${liveRef.origin}${liveRef.segment === null ? '' : ` · segment ${liveRef.segment}`}`
        : 'Coordinate frame unavailable';
  const key = JSON.stringify([displayedSource, frame, reset]);
  const select3D = () => {
    if (!('WebGL2RenderingContext' in window)) setWebglError(true);
    else { setWebglError(false); setView('3d'); }
  };
  return <div className="spatial-body">
    <div className="spatial-toolbar">
      <div className="map-controls" role="group" aria-label="Spatial view">
        <button aria-pressed={view === '2d'} onClick={() => setView('2d')}>2D top-down</button>
        <button aria-pressed={view === '3d'} onClick={select3D}>3D orbit</button>
      </div>
      <select aria-label="Coordinate layer" value={displayedSource} onChange={event => setSource(event.target.value as typeof source)}>
        <option value="estimated">Estimated map</option>
        {eligibleCloud && cloud?.local && <option value="local">Sensor-local scan</option>}
        {scenario && <option value="scenario">Simulation scenario reference</option>}
      </select>
      <span className="intel-muted">{frame} · metres</span>
    </div>
    {cloudReason && <p className="intel-muted">{cloudReason}</p>}
    {incidentReason && <p className="intel-muted">{incidentReason}</p>}
    {webglError && <Caveat>WebGL unavailable. The 2D map remains available.</Caveat>}
    {displayedSource === 'scenario' && <Caveat>Configured facility at mission start. This reference is independent of the estimated map.</Caveat>}
    {displayedSource === 'local' && <Caveat>LiDAR returns in sensor coordinates. A compatible map pose was unavailable.</Caveat>}
    {displayedSource === 'estimated' && !hasPose && <Caveat>{nav.position ? 'Retained position withheld from the current map marker.' : 'Current position unavailable.'}</Caveat>}
    <div className="spatial-visual">
      {view === '2d' ? <Map2D scene={scene} key={key} /> : <>
        <div className="spatial-viewport" aria-label="Interactive 3D map">
          <View3D scene={scene} reset={reset} key={key} onFailure={fallback} />
          <div className="map-actions"><button onClick={() => setReset(value => value + 1)}>Reset view</button></div>
        </div>
        <span className="intel-muted">Orbit by dragging · Scroll to zoom · Right-drag to pan · X red, Y green, Z blue</span>
      </>}
      {eligibleCloud && cloud && displayedSource !== 'scenario' && (!cloud.local || displayedSource === 'local') &&
        <div className="intel-muted">{cloud.points.length.toLocaleString()} of {cloud.total.toLocaleString()} returns · {cloud.sensor} · {cloud.time} ns
          {cloud.time !== now ? ` · earlier scan (${duration(String(BigInt(now!) - BigInt(cloud.time)))})` : ' · current scan'}</div>}
    </div>
    {displayedSource !== 'scenario' && <div className="layer-controls" aria-label="Visible layers">
      {Object.entries(layerLabels).map(([id, name]) => {
        const key = id as keyof typeof layers;
        return <label key={key}><input type="checkbox" checked={layers[key]} onChange={event => setLayers(v => ({ ...v, [key]: event.target.checked }))} />{name}</label>;
      })}
    </div>}
    <div className="spatial-status">
      <div><strong>{selected === 'demo' ? 'Simulated drone' : 'Recorded handheld platform'}</strong>
        <span>{label(nav.mode)} · {nav.sources.length ? nav.sources.map(source => source.toUpperCase()).join(' + ') : 'No active navigation source'}</span>
        <span>Position {nav.position ? label(nav.positionKind) : 'unavailable'}{nav.positionUncertainty != null ? ` · ±${nav.positionUncertainty.toFixed(2)} m` : ''}
          {' · '}Orientation {nav.orientationAvailable ? nav.orientation ? 'shown' : 'in a separate frame' : 'unavailable'}
          {nav.orientationUncertainty != null ? ` · ±${nav.orientationUncertainty.toFixed(2)} rad` : ''}</span>
      </div>
      <div><strong>GPS {label(nav.gpsStatus)}</strong>
        {selected === 'navigation' && <span>Reference-derived simulated GPS · recorded LiDAR and IMU</span>}
        {selected === 'navigation_extended' && <span>No GPS stream · recorded LiDAR and IMU</span>}
        <span>Return {nav.returnRequested ? `requested · ${label(nav.returnTrigger ?? 'operator')}` : 'inactive'}</span>
        <button disabled={!canControl} onClick={() => onReturn(!nav.returnRequested)}>{nav.returnRequested ? 'Cancel return request' : 'Request historical return'}</button>
      </div>
      <div><strong>Route assessment</strong>
        <span>{route.summary}</span>
        {assessment?.routes.map(route => <span key={route.name} style={{ color: routeColors[route.status as keyof typeof routeColors] }}>
          {label(route.name)} · {label(route.kind)} · {label(route.status)}{route.distance === null ? '' : ` · ${route.distance.toFixed(1)} m`}
          {route.truncated ? ' · map clipped' : ''}{route.reasons.length ? ` · ${label(route.reasons[0])}` : ''}</span>)}
        {route.alternative && <span>{route.alternative}{assessment?.alternative?.reasons.length
          ? ` · ${label(assessment.alternative.reasons[0])}` : ''}</span>}
      </div>
    </div>
    <p className="intel-muted">Solid cyan · estimated track · dashed cyan · predicted link. Sampled rays indicate observed ray support. Route candidates are for operator review.</p>
  </div>;
}
