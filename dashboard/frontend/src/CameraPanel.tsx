import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CameraName, Snapshot, Visualization } from './api.ts';
import { cameraTarget, displayedCamera, emptyCameraBuffer, settleCameraBuffer, updateCameraBuffer } from './cameraBuffer.ts';
import { displayBounds } from './overlayGeometry.ts';
import { VisualizationFrame } from './VisualizationFrame';
import { IgniteRgbPlayback } from './IgniteRgbPlayback';
import type { ReactNode } from 'react';

const modelLabels = { person: 'YOLO', fire: 'FireWatch', thermal: 'Thermal relative intensity' };

const labels = {
  current: 'Current', cached: 'Cached', stale: 'Stale',
  unavailable: 'Unavailable', blackout: 'Blackout',
};
const descriptions = {
  current: 'Loading published frame…',
  cached: 'Loading retained frame…',
  stale: 'Frame withheld because it is stale or frozen.',
  unavailable: 'No frame available for this published tick.',
  blackout: 'Camera blackout reported.',
};

export function CameraPanel({ name, cameras, recorded, overlays, contained, expandedTools, ignite, sensor, injected, nativeSpeed, returning, referenceReturn }: {
  name: CameraName;
  cameras: Snapshot['cameras'];
  recorded: boolean;
  overlays: boolean;
  contained: boolean;
  expandedTools?: ReactNode;
  ignite?: boolean;
  sensor?: Visualization['sensors'][number];
  injected?: boolean;
  nativeSpeed?: number;
  returning?: boolean;
  referenceReturn?: boolean;
}) {
  const feed = cameras?.feeds[name];
  const historical = cameras?.historical === true;
  const target = useMemo(() => cameraTarget(name, cameras), [name, cameras]);
  const first = useRef<HTMLImageElement>(null);
  const second = useRef<HTMLImageElement>(null);
  const [buffer, setBuffer] = useState(emptyCameraBuffer);
  const title = name === 'rgb' ? 'RGB camera' : 'Thermal camera';
  const displayed = displayedCamera(buffer, target);
  const failed = !!target && buffer.failed === target.url;
  const status = displayed?.status ?? (failed ? 'unavailable' : feed?.status ?? 'unavailable');
  const showImage = displayed !== null;
  const badge = target && !showImage && !failed ? 'Loading' : labels[status];
  const frame = displayed?.target.frame ?? (!target ? feed?.frame : null);
  const description = failed ? 'The frame could not be loaded.'
    : recorded ? descriptions[status] : 'Footage is available only during recorded fire replay.';
  const firstThermal = sensor?.reasons.includes('waiting_for_first_measurement');
  const missing = sensor && (!firstThermal || injected) &&
    (sensor.delivery === 'unavailable' || ['unavailable', 'invalid', 'failed'].includes(sensor.health));
  const igniteStatus = !sensor ? 'INITIALIZING CAMERA' : firstThermal && !injected ? 'WAITING FOR FIRST MEASUREMENT'
    : missing ? (name === 'rgb' ? 'RGB FEED LOST' : 'THERMAL FEED LOST')
    : sensor.recovery === 'recovering' ? 'SENSOR RECOVERY IN PROGRESS'
    : sensor.recovery === 'restored' ? 'FEED RESTORED'
    : sensor.health === 'degraded' ? 'SIGNAL DEGRADED'
    : sensor.health === 'stale' || failed || (target && !showImage) ? 'FEED DELAYED' : badge;
  const igniteDescription = !sensor ? 'Waiting for the first published camera decision.'
    : firstThermal && !injected ? 'Waiting for the first synchronized thermal sample.'
    : missing ? (name === 'rgb' ? 'No incoming visual signal' : 'Infrared measurements unavailable')
    : failed ? 'The published image transfer failed.' : 'Waiting for an eligible published image.';

  useLayoutEffect(() => setBuffer(value => updateCameraBuffer(value, target)), [target]);
  const pending = buffer.pending;
  useLayoutEffect(() => {
    if (!pending) return;
    const image = (pending.slot === 0 ? first : second).current!;
    let settled = false;
    function finish(success: boolean) {
      if (settled) return;
      settled = true;
      window.clearTimeout(timeout);
      if (!success) image.removeAttribute('src');
      setBuffer(value => settleCameraBuffer(value, pending!, success));
    }
    const timeout = window.setTimeout(() => finish(false), 10_000);
    image.src = pending.target.url;
    void image.decode().then(() => finish(true), () => finish(false));
    return () => {
      window.clearTimeout(timeout);
      if (!settled) {
        settled = true;
        image.removeAttribute('src');
      }
    };
  }, [pending]);

  useLayoutEffect(() => {
    if (displayed?.slot !== 0 && pending?.slot !== 0) first.current?.removeAttribute('src');
    if (displayed?.slot !== 1 && pending?.slot !== 1) second.current?.removeAttribute('src');
  }, [displayed?.slot, pending?.slot]);

  return <VisualizationFrame title={title} className="camera-panel" expandedTools={expandedTools}
    tools={<span className={`camera-badge ${status}`}>{historical ? 'Recording ended — historical footage' : ignite ? igniteStatus : badge}</span>}>
    <div className={contained ? 'camera-viewport' : 'camera-viewport camera-original'}>
      <img ref={first} alt={`${title} from recorded fire replay`} hidden={displayed?.slot !== 0} />
      <img ref={second} alt={`${title} from recorded fire replay`} hidden={displayed?.slot !== 1} />
      {!historical && overlays && !(ignite && name === 'rgb' && (injected || missing)) &&
        showImage && frame?.display_width && frame.display_height && frame.overlays.some(group => group.boxes.length > 0) &&
        <svg className="detection-layer" viewBox={`0 0 ${frame.display_width} ${frame.display_height}`}
          preserveAspectRatio="xMidYMid meet" aria-label="Detections on the displayed frame">
          {frame.overlays.flatMap(group => group.boxes.map((box, index) => {
            const bounds = displayBounds(box.bounds, frame.original_width, frame.original_height,
              frame.display_width!, frame.display_height!);
            if (!bounds) return null;
            const label = box.confidence === null ? box.label : box.label + ' ' + Math.round(box.confidence * 100) + '%';
            const textX = Math.max(3, Math.min(bounds.x + 3, frame.display_width! - label.length * frame.display_height! / 34));
            return <g key={`${group.model}-${index}`} className={group.model}>
              <rect {...bounds} vectorEffect="non-scaling-stroke" />
              {frame.sensor_id === 'ignite_thermal' ? <title>{label}</title> :
                <text x={textX} y={Math.max(frame.display_height! / 21, bounds.y - 4)}
                  fontSize={frame.display_height! / 24} paintOrder="stroke">{label}</text>}
            </g>;
          }))}
        </svg>}
      {!showImage && <p>{historical && !target ? 'No eligible final frame was available.' : ignite && !historical ? igniteDescription : description}</p>}
      {ignite && name === 'rgb' && !historical && nativeSpeed !== undefined && !injected && !missing &&
        sensor?.availability === 'healthy' && sensor?.freshness === 'healthy' && sensor.source_timestamp_ns !== null &&
        <IgniteRgbPlayback key={cameras?.clock_id ?? 'acquiring'}
          watermark={Number(BigInt(sensor.source_timestamp_ns)) / 1e9}
          speed={nativeSpeed} overlays={overlays} frame={feed?.frame ?? null} fireHistory={cameras?.ignite_rgb_overlays} />}
    </div>
    <div className="camera-caption">
      {ignite && historical && missing && <span>{name === 'rgb' ? 'RGB FEED LOST' : 'THERMAL FEED LOST'}</span>}
      {ignite && historical && returning && <span>Emergency return active</span>}
      {ignite && historical && referenceReturn && <span>Simulated reference return playback active</span>}
      {ignite && !historical && missing && <span>{injected ? 'Operator-injected sensor outage' : 'Monitoring for signal recovery'}</span>}
      {frame
        ? <><span>{frame.sensor_id} · {frame.original_width} × {frame.original_height}</span>
            <span>Frame {frame.frame_index} · Source {frame.source_timestamp_ns} ns</span>
            {displayed?.status === 'cached' && cameras && <span>Earlier by {(Number(BigInt(cameras.decision_timestamp_ns) -
              BigInt(frame.aligned_timestamp_ns)) / 1e9).toFixed(3)} s</span>}</>
        : <span>{recorded ? 'Awaiting eligible footage' : 'Recorded fire source only'}</span>}
      {!historical && showImage && (frame?.overlays.length ? frame.overlays.map(group =>
        <span key={group.model}>{modelLabels[group.model]} · {group.state === 'observed'
          ? `${status === 'cached' ? 'Cached frame' : 'Frame matched'} · ${group.boxes.length || 'No'} detections`
          : group.state === 'stale' ? 'Stale evidence withheld' : 'Evidence unavailable for this frame'}</span>)
        : <span>Detection evidence unavailable for this frame</span>)}
      {!historical && showImage && frame?.sensor_id === 'ignite_rgb' && <span>RGB candidates are unconfirmed</span>}
    </div>
  </VisualizationFrame>;
}
