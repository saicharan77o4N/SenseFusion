import { useLayoutEffect, useRef, useState } from 'react';
import type { CameraFeed, IgniteRgbOverlayHistory } from './api.ts';
import { eligibleNativeRgb, nativeFireOverlays, nativeRgbControl } from './videoSync.ts';

export function IgniteRgbPlayback({ watermark, speed, overlays, frame, fireHistory }: {
  watermark: number; speed: number; overlays: boolean; frame: CameraFeed['frame'];
  fireHistory: IgniteRgbOverlayHistory;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef({ watermark, speed, overlays, frame, fireHistory });
  const drawn = useRef<number | null>(null);
  const [metrics, setMetrics] = useState<string | null>(null);

  useLayoutEffect(() => {
    latest.current = { watermark, speed, overlays, frame, fireHistory };
    if (drawn.current !== null && !eligibleNativeRgb(drawn.current, watermark)) {
      canvas.current?.setAttribute('hidden', '');
      drawn.current = null;
    }
  }, [watermark, speed, overlays, frame, fireHistory]);

  useLayoutEffect(() => {
    const decoder = video.current!;
    const output = canvas.current!;
    const context = output.getContext('2d', { alpha: false });
    if (!context || typeof decoder.requestVideoFrameCallback !== 'function') return;
    let callback = 0;
    let lastSeek = -Infinity;
    let lastReport = performance.now();
    let painted = 0;
    const recent: { at: number; frames: number; milliseconds: number }[] = [];
    let playing = false;
    let initialized = false;
    let failed = false;
    decoder.src = '/api/recording/ignite/rgb';

    const paint: VideoFrameRequestCallback = (_, metadata) => {
      const live = latest.current;
      if (eligibleNativeRgb(metadata.mediaTime, live.watermark)) {
        context.drawImage(decoder, 0, 0, output.width, output.height);
        if (live.overlays) {
          context.font = '14px sans-serif';
          context.lineWidth = 1.5;
          const analyzed = live.frame;
          if (analyzed && Math.abs(metadata.mediaTime - analyzed.source_timestamp_seconds) <= .000002) {
            const person = analyzed.overlays.find(group => group.model === 'person' && group.state === 'observed');
            context.strokeStyle = context.fillStyle = '#94ffd3';
            for (const box of person?.boxes ?? []) drawBox(box, analyzed.original_width, analyzed.original_height);
          }
          if (live.fireHistory) {
            const { width, height } = live.fireHistory;
            context.strokeStyle = context.fillStyle = '#ff9869';
            for (const box of nativeFireOverlays(live.fireHistory, metadata.mediaTime)) {
              drawBox(box, width, height, box.held ? ` (held from ${box.sourceTime.toFixed(2)} s)` : '');
            }
          }
        }
        drawn.current = metadata.mediaTime;
        output.removeAttribute('hidden');
        painted++;
      }
      callback = decoder.requestVideoFrameCallback(paint);
    };

    function drawBox(box: { bounds: number[]; confidence: number | null; label: string }, width: number, height: number,
      suffix = '') {
      const sx = output.width / width;
      const sy = output.height / height;
      const [x, y, right, bottom] = box.bounds;
      context!.strokeRect(x * sx, y * sy, (right - x) * sx, (bottom - y) * sy);
      const label = box.confidence === null ? box.label : `${box.label} ${Math.round(box.confidence * 100)}%`;
      context!.fillText(label + suffix, x * sx, Math.max(14, y * sy - 4));
    }
    callback = decoder.requestVideoFrameCallback(paint);
    const timer = window.setInterval(() => {
      const now = performance.now();
      const { watermark: limit, speed: requested } = latest.current;
      if (decoder.error || failed) {
        output.setAttribute('hidden', '');
        setMetrics(null);
        return;
      }
      if (!decoder.readyState || decoder.seeking) return;
      if (!initialized) {
        initialized = true;
        if (limit > .25) {
          decoder.currentTime = limit - .22;
          lastSeek = now;
          return;
        }
      }
      const decision = nativeRgbControl(decoder.currentTime, limit, requested, (now - lastSeek) / 1000);
      if (decision.seek !== null) {
        decoder.pause();
        decoder.currentTime = decision.seek;
        lastSeek = now;
      } else if (decision.pause) decoder.pause();
      else {
        decoder.playbackRate = decision.rate;
        if (decoder.paused && !playing) {
          playing = true;
          void decoder.play().catch(error => { if (error.name !== 'AbortError') failed = true; })
            .finally(() => { playing = false; });
        }
      }
      if (now - lastReport >= 1000) {
        recent.push({ at: now, frames: painted, milliseconds: now - lastReport });
        while (recent.length > 1 && now - recent[0].at >= 8000) recent.shift();
        const frames = recent.reduce((sum, row) => sum + row.frames, 0);
        const milliseconds = recent.reduce((sum, row) => sum + row.milliseconds, 0);
        setMetrics(drawn.current === null ? null :
          `Native RGB · ${(frames * 1000 / milliseconds).toFixed(1)} fps over ${(milliseconds / 1000).toFixed(0)} s · ${Math.max(0, limit - drawn.current).toFixed(2)} s behind decision`);
        lastReport = now;
        painted = 0;
      }
    }, 40);
    return () => {
      window.clearInterval(timer);
      decoder.cancelVideoFrameCallback(callback);
      decoder.pause();
      decoder.removeAttribute('src');
      decoder.load();
    };
  }, []);

  return <>
    <video className="ignite-rgb-decoder" ref={video} muted playsInline preload="auto" aria-hidden="true" />
    <canvas className="ignite-rgb-display" ref={canvas} width={960} height={540} hidden aria-label="Synchronized IGNITE RGB recording" />
    {metrics && <small className="ignite-rgb-timing">{metrics}</small>}
  </>;
}
