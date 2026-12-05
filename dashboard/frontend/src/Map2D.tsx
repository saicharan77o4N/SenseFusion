import { memo, useEffect, useRef, useState } from 'react';
import { sceneBounds } from './spatialScene.ts';
import type { SpatialScene } from './spatialScene.ts';

export const Map2D = memo(function Map2D({ scene }: { scene: SpatialScene }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ x: number; y: number } | null>(null);
  const [view, setView] = useState({ zoom: 1, x: 0, y: 0 });

  useEffect(() => {
    const element = canvas.current!;
    let scheduled = 0;
    const draw = () => {
      const width = element.clientWidth, height = element.clientHeight;
      if (!width || !height) return;
      const dpr = Math.min(2, window.devicePixelRatio);
      element.width = width * dpr;
      element.height = height * dpr;
      const ctx = element.getContext('2d');
      if (!ctx) return;
      ctx.scale(dpr, dpr);
      const { center, span } = sceneBounds(scene);
      const scale = Math.min(width, height) * .82 / span * view.zoom;
      const x = (value: number) => width / 2 + view.x + (value - center[0]) * scale;
      const y = (value: number) => height / 2 + view.y - (value - center[1]) * scale;
      const grid = Math.max(1, 10 ** Math.floor(Math.log10(span / view.zoom / 4)));
      ctx.strokeStyle = '#25393b';
      ctx.beginPath();
      for (let offset = (x(0) % (grid * scale)); offset < width; offset += grid * scale) {
        ctx.moveTo(offset, 0); ctx.lineTo(offset, height);
      }
      for (let offset = (y(0) % (grid * scale)); offset < height; offset += grid * scale) {
        ctx.moveTo(0, offset); ctx.lineTo(width, offset);
      }
      ctx.stroke();
      for (const box of scene.boxes) {
        ctx.fillStyle = '#637f89';
        ctx.fillRect(x(box.minimum[0]), y(box.maximum[1]), (box.maximum[0] - box.minimum[0]) * scale,
          (box.maximum[1] - box.minimum[1]) * scale);
      }
      for (const cloud of scene.clouds) {
        ctx.fillStyle = cloud.color;
        const size = Math.max(1.4, cloud.size * scale);
        for (const point of cloud.points) ctx.fillRect(x(point[0]) - size / 2, y(point[1]) - size / 2, size, size);
      }
      for (const line of scene.lines) {
        ctx.strokeStyle = line.color; ctx.lineWidth = 2;
        ctx.setLineDash(line.dashed ? [5, 4] : []);
        ctx.beginPath(); ctx.moveTo(x(line.a[0]), y(line.a[1])); ctx.lineTo(x(line.b[0]), y(line.b[1])); ctx.stroke();
      }
      ctx.setLineDash([]);
      ctx.font = '12px Segoe UI';
      for (const marker of scene.markers) {
        ctx.strokeStyle = marker.color; ctx.fillStyle = marker.color;
        const cx = x(marker.at[0]), cy = y(marker.at[1]);
        ctx.beginPath(); ctx.arc(cx, cy, Math.max(3, marker.radius * scale), 0, Math.PI * 2); ctx.stroke();
        if (marker.label) ctx.fillText(marker.label, cx + 6, cy - 7);
      }
      const scaleMeters = Math.max(.1, 10 ** Math.floor(Math.log10(90 / scale)));
      ctx.fillStyle = '#d9e8e9'; ctx.strokeStyle = '#d9e8e9';
      ctx.fillText('+X → · +Y ↑', 14, 23);
      ctx.fillText(`${scaleMeters} m`, 14, height - 23);
      ctx.beginPath(); ctx.moveTo(14, height - 14); ctx.lineTo(14 + scaleMeters * scale, height - 14); ctx.stroke();
    };
    const refresh = () => { cancelAnimationFrame(scheduled); scheduled = requestAnimationFrame(draw); };
    const observer = new ResizeObserver(refresh);
    observer.observe(element);
    refresh();
    return () => { observer.disconnect(); cancelAnimationFrame(scheduled); };
  }, [scene, view]);

  return <div className="spatial-viewport">
    <canvas ref={canvas} aria-label="Top-down XY map in metres" className="map-canvas"
      onPointerDown={event => { drag.current = { x: event.clientX, y: event.clientY }; event.currentTarget.setPointerCapture(event.pointerId); }}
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
      <button type="button" onClick={() => setView({ zoom: 1, x: 0, y: 0 })}>Reset view</button>
    </div>
  </div>;
});
