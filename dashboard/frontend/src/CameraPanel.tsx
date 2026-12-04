import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Camera, Maximize, Thermometer } from 'lucide-react';
import type { CameraName, Snapshot } from './api.ts';
import { cameraTarget, displayedCamera, emptyCameraBuffer, settleCameraBuffer, updateCameraBuffer } from './cameraBuffer.ts';
import { displayBounds } from './overlayGeometry.ts';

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

export function CameraPanel({ name, cameras, recorded }: {
  name: CameraName;
  cameras: Snapshot['cameras'];
  recorded: boolean;
}) {
  const feed = cameras?.feeds[name];
  const target = useMemo(() => cameraTarget(name, cameras), [name, cameras]);
  const viewport = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLImageElement>(null);
  const second = useRef<HTMLImageElement>(null);
  const [buffer, setBuffer] = useState(emptyCameraBuffer);
  const [fullscreenError, setFullscreenError] = useState(false);
  const title = name === 'rgb' ? 'RGB camera' : 'Thermal camera';
  const displayed = displayedCamera(buffer, target);
  const failed = !!target && buffer.failed === target.url;
  const status = failed ? 'unavailable' : displayed?.status ?? feed?.status ?? 'unavailable';
  const showImage = displayed !== null;
  const badge = target && !showImage && !failed ? 'Loading' : labels[status];
  const frame = displayed?.target.frame ?? (!target ? feed?.frame : null);
  const description = failed ? 'The frame could not be loaded.'
    : recorded ? descriptions[status] : 'Footage is available only during recorded fire replay.';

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

  async function fullscreen() {
    try {
      if (document.fullscreenElement === viewport.current) await document.exitFullscreen();
      else await viewport.current?.requestFullscreen();
      setFullscreenError(false);
    } catch {
      setFullscreenError(true);
    }
  }

  return <section className="panel camera-panel" aria-labelledby={`camera-${name}`}>
    <div className="panel-heading">
      <h2 id={`camera-${name}`}>{name === 'rgb' ? <Camera aria-hidden="true" /> : <Thermometer aria-hidden="true" />}{title}</h2>
      <span className={`camera-badge ${status}`}>{badge}</span>
    </div>
    <div className="camera-viewport" ref={viewport}>
      <img ref={first} alt={`${title} from recorded fire replay`} hidden={displayed?.slot !== 0} />
      <img ref={second} alt={`${title} from recorded fire replay`} hidden={displayed?.slot !== 1} />
      {showImage && frame?.display_width && frame.display_height && frame.overlays.some(group => group.boxes.length > 0) &&
        <svg className="detection-layer" viewBox={`0 0 ${frame.display_width} ${frame.display_height}`}
          preserveAspectRatio="xMidYMid meet" aria-label="Detections on the displayed frame">
          {frame.overlays.flatMap(group => group.boxes.map((box, index) => {
            const bounds = displayBounds(box.bounds, frame.original_width, frame.original_height,
              frame.display_width!, frame.display_height!);
            if (!bounds) return null;
            const label = box.confidence === null ? box.label : `${box.label} ${Math.round(box.confidence * 100)}%`;
            return <g key={`${group.model}-${index}`} className={group.model}>
              <rect {...bounds} vectorEffect="non-scaling-stroke" />
              <text x={bounds.x + 3} y={Math.max(frame.display_height! / 24, bounds.y - 4)}
                fontSize={frame.display_height! / 24} paintOrder="stroke">{label}</text>
            </g>;
          }))}
        </svg>}
      {!showImage && <p>{description}</p>}
      <span className={`camera-fullscreen-status camera-badge ${status}`}>{title} · {badge}</span>
      <button className="camera-fullscreen" type="button" onClick={() => void fullscreen()} data-visible={showImage}
        aria-label={`Toggle fullscreen for ${title}`}><Maximize aria-hidden="true" /> Fullscreen</button>
    </div>
    <div className="camera-caption">
      {frame
        ? <><span>{frame.sensor_id} · {frame.original_width} × {frame.original_height}</span>
            <span>Source time {frame.source_timestamp_ns} ns</span></>
        : <span>{recorded ? 'Awaiting eligible footage' : 'Recorded fire source only'}</span>}
      {fullscreenError && <span role="status">Fullscreen is unavailable.</span>}
      {showImage && (frame?.overlays.length ? frame.overlays.map(group =>
        <span key={group.model}>{modelLabels[group.model]} · {group.state === 'observed'
          ? `${status === 'cached' ? 'Cached frame' : 'Frame matched'} · ${group.boxes.length || 'No'} detections`
          : group.state === 'stale' ? 'Stale evidence withheld' : 'Evidence unavailable for this frame'}</span>)
        : <span>Detection evidence unavailable for this frame</span>)}
    </div>
  </section>;
}
