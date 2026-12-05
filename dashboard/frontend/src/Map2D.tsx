import { memo, useEffect, useRef, useState } from 'react';
import { sceneBounds } from './spatialScene.ts';
import type { SpatialScene, MapAppearance } from './spatialScene.ts';

const hasGeometry = (scene: SpatialScene) =>
  scene.clouds.some(cloud => cloud.points.length > 0) || scene.lines.length > 0 || scene.markers.length > 0 || scene.boxes.length > 0;

export const Map2D = memo(function Map2D({ scene, appearance }: { scene: SpatialScene; appearance: MapAppearance }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ x: number; y: number } | null>(null);
  const [view, setView] = useState({ zoom: 1, x: 0, y: 0 });
  const [fitted, setFitted] = useState<ReturnType<typeof sceneBounds> | null>(null);
  const [initial] = useState(() => sceneBounds(scene));
  const automaticBounds = useRef<ReturnType<typeof sceneBounds> | null>(null);
  const latest = useRef({ scene, view, fitted, appearance });
  latest.current = { scene, view, fitted, appearance };
  const scheduleDraw = useRef<() => void>(() => {});

  useEffect(() => {
    const element = canvas.current!;
    let scheduled = 0;
    const draw = () => {
      const { scene: currentScene, view: currentView, fitted: currentFitted, appearance: currentAppearance } = latest.current;
      const width = element.clientWidth, height = element.clientHeight;
      if (!width || !height) return;
      const dpr = Math.min(2, window.devicePixelRatio);
      const pixelWidth = Math.max(1, Math.round(width * dpr));
      const pixelHeight = Math.max(1, Math.round(height * dpr));
      if (element.width !== pixelWidth) element.width = pixelWidth;
      if (element.height !== pixelHeight) element.height = pixelHeight;
      const ctx = element.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(pixelWidth / width, 0, 0, pixelHeight / height, 0, 0);
      ctx.clearRect(0, 0, width, height);
      if (!automaticBounds.current && hasGeometry(currentScene)) {
        automaticBounds.current = sceneBounds(currentScene);
      }
      const { center, size } = currentFitted ?? automaticBounds.current ?? initial;
      const scale = Math.min(width / Math.max(6, size[0]), height / Math.max(6, size[1])) * .89 * currentView.zoom;
      const x = (value: number) => width / 2 + currentView.x + (value - center[0]) * scale;
      const y = (value: number) => height / 2 + currentView.y - (value - center[1]) * scale;
      const grid = Math.max(.1, 10 ** Math.floor(Math.log10(Math.max(width, height) / scale / 4)));
      if (currentAppearance.grid) {
      ctx.strokeStyle = '#26363f';
      ctx.lineWidth = .65;
      ctx.beginPath();
      for (let offset = (x(0) % (grid * scale)); offset < width; offset += grid * scale) {
        ctx.moveTo(offset, 0); ctx.lineTo(offset, height);
      }
      for (let offset = (y(0) % (grid * scale)); offset < height; offset += grid * scale) {
        ctx.moveTo(0, offset); ctx.lineTo(width, offset);
      }
      ctx.stroke();
      }
      for (const box of currentScene.boxes) {
        ctx.fillStyle = box.id.includes('wall') ? '#6d8b99' : '#9f845b';
        ctx.fillRect(x(box.minimum[0]), y(box.maximum[1]), (box.maximum[0] - box.minimum[0]) * scale,
          (box.maximum[1] - box.minimum[1]) * scale);
      }
      for (const cloud of currentScene.clouds) {
        ctx.fillStyle = cloud.color;
        const history = cloud.color === '#5e819d';
        const returns = cloud.color === '#b5e0f4' || history;
        const size = returns ? currentAppearance.pointSize * (history ? .8 : 1) : Math.max(3, Math.min(7, cloud.size * scale));
        ctx.globalAlpha = returns ? currentAppearance.opacity * (history ? .36 : 1) : .95;
        ctx.beginPath();
        for (const point of cloud.points) {
          const px = x(point[0]), py = y(point[1]), r = size / 2;
          ctx.moveTo(px + r, py); ctx.arc(px, py, r, 0, Math.PI * 2);
        }
        ctx.fill(); ctx.globalAlpha = 1;
      }
      for (const line of currentScene.lines) {
        ctx.strokeStyle = line.color; ctx.lineWidth = 1.8;
        ctx.setLineDash(line.dashed ? [5, 4] : []);
        ctx.beginPath(); ctx.moveTo(x(line.a[0]), y(line.a[1])); ctx.lineTo(x(line.b[0]), y(line.b[1])); ctx.stroke();
      }
      ctx.setLineDash([]);
      ctx.font = '12px Segoe UI';
      for (const marker of [...currentScene.markers].sort((a, b) => Number(!!a.label) - Number(!!b.label))) {
        ctx.strokeStyle = marker.color; ctx.fillStyle = marker.color;
        const cx = x(marker.at[0]), cy = y(marker.at[1]);
        const platform = marker.label === 'Platform' || marker.label === 'Drone';
        ctx.beginPath();
        if (platform) {
          const size = Math.max(7, Math.min(12, marker.radius * scale));
          ctx.arc(cx, cy, size, 0, Math.PI * 2); ctx.fillStyle = '#12272a'; ctx.fill();
          ctx.strokeStyle = marker.color; ctx.lineWidth = 1.5; ctx.stroke();
          ctx.beginPath(); ctx.moveTo(cx - size * .45, cy - size * .45); ctx.lineTo(cx + size * .45, cy + size * .45);
          ctx.moveTo(cx + size * .45, cy - size * .45); ctx.lineTo(cx - size * .45, cy + size * .45); ctx.stroke();
          ctx.fillStyle = marker.color;
        } else {
          if (!marker.label) ctx.setLineDash([4, 4]);
          ctx.arc(cx, cy, Math.max(4, marker.radius * scale), 0, Math.PI * 2);
          if (!marker.label) { ctx.globalAlpha = .09; ctx.fill(); ctx.globalAlpha = .72; }
          ctx.lineWidth = 1.25; ctx.stroke(); ctx.globalAlpha = 1;
          ctx.setLineDash([]);
        }
        if (marker.label) ctx.fillText(marker.label, cx + 10, cy - 9);
      }
      const scaleMeters = Math.max(.1, 10 ** Math.floor(Math.log10(90 / scale)));
      ctx.fillStyle = '#d9e8e9'; ctx.strokeStyle = '#d9e8e9';
      ctx.fillText('+X → · +Y ↑', 14, 23);
      ctx.fillText(`${scaleMeters} m`, 14, height - 23);
      ctx.beginPath(); ctx.moveTo(14, height - 14); ctx.lineTo(14 + scaleMeters * scale, height - 14); ctx.stroke();
    };
    const refresh = () => { cancelAnimationFrame(scheduled); scheduled = requestAnimationFrame(draw); };
    scheduleDraw.current = refresh;
    const observer = new ResizeObserver(refresh);
    observer.observe(element);
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      setFitted(value => value ?? automaticBounds.current ?? initial);
      setView(value => ({ ...value, zoom: Math.max(.25, Math.min(12, value.zoom * (event.deltaY > 0 ? .86 : 1.16))) }));
    };
    element.addEventListener('wheel', wheel, { passive: false });
    refresh();
    return () => {
      scheduleDraw.current = () => {};
      observer.disconnect();
      element.removeEventListener('wheel', wheel);
      cancelAnimationFrame(scheduled);
    };
  }, [initial]);

  useEffect(() => { scheduleDraw.current(); }, [scene, view, fitted, appearance]);

  return <div className="spatial-viewport">
    <canvas ref={canvas} aria-label="Top-down XY map in metres" className="map-canvas"
      onPointerDown={event => { setFitted(value => value ?? automaticBounds.current ?? initial);
        drag.current = { x: event.clientX, y: event.clientY }; event.currentTarget.setPointerCapture(event.pointerId); }}
      onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}
      onPointerMove={event => {
        if (!drag.current) return;
        const dx = event.clientX - drag.current.x, dy = event.clientY - drag.current.y;
        drag.current = { x: event.clientX, y: event.clientY };
        setView(old => ({ ...old, x: old.x + dx, y: old.y + dy }));
      }} />
    <div className="map-actions" aria-label="Map view controls">
      <button type="button" aria-label="Zoom out" onClick={() => setView(v => ({ ...v, zoom: Math.max(.25, v.zoom / 1.25) }))}>−</button>
      <button type="button" aria-label="Zoom in" onClick={() => setView(v => ({ ...v, zoom: Math.min(8, v.zoom * 1.25) }))}>+</button>
      <button type="button" onClick={() => { setFitted(sceneBounds(scene)); setView({ zoom: 1, x: 0, y: 0 }); }}>Fit view</button>
      <button type="button" onClick={() => { setFitted(automaticBounds.current ?? initial); setView({ zoom: 1, x: 0, y: 0 }); }}>Reset view</button>
    </div>
  </div>;
});
