import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Camera, Maximize, Thermometer } from 'lucide-react';
import type { Playback } from './api.ts';
import { sourceTimes, videoCorrection } from './videoSync.ts';

const textTime = (value: number | null) => value === null ? '—' : `${value.toFixed(3)} s`;
const seconds = (ns: string | null) => ns === null ? null : Number(BigInt(ns)) / 1e9;

function presented(video: HTMLVideoElement) {
  const quality = video.getVideoPlaybackQuality?.();
  return quality ? quality.totalVideoFrames - quality.droppedVideoFrames : null;
}

export function NativeVideoPair({ playback, suspended }: { playback: Playback; suspended: boolean }) {
  const rgb = useRef<HTMLVideoElement>(null);
  const thermal = useRef<HTMLVideoElement>(null);
  const [metrics, setMetrics] = useState<{ time: number; error: number; fps: (number | null)[] } | null>(null);
  const [notice, setNotice] = useState('');
  const settings = useRef({ playback, suspended });
  useLayoutEffect(() => { settings.current = { playback, suspended }; }, [playback, suspended]);

  useEffect(() => {
    const a = rgb.current!;
    const b = thermal.current!;
    const pair = [a, b];
    a.src = '/api/recording/fire/rgb';
    b.src = '/api/recording/fire/thermal';
    let initialized = false;
    let lastSeek = -Infinity;
    let lastReport = performance.now() / 1000;
    let previousCounts = pair.map(presented);
    let paused = false;
    let processed: string | null = null;
    let playError = false;
    let playing = false;
    let disposed = false;
    const pauseBoth = () => pair.forEach(video => video.pause());
    const seekPair = (missionTime: number, offset: number, now: number) => {
      const target = sourceTimes(missionTime, offset);
      a.currentTime = Math.min(a.duration, target.rgb);
      b.currentTime = Math.min(b.duration, target.thermal);
      lastSeek = now;
    };

    const update = () => {
      const now = performance.now() / 1000;
      const { playback: p, suspended: held } = settings.current;
      const runtime = p.runtime;
      const offset = runtime.recording_alignment!.thermal_offset_seconds;
      if (a.error || b.error) {
        pauseBoth();
        setNotice('Native video unavailable. Switch to Synchronized evidence (JPEG).');
        return;
      }
      if (pair.some(video => video.readyState < 1 || !Number.isFinite(video.duration))) return;
      const stepped = paused && runtime.state === 'paused' && runtime.last_timestamp_ns !== processed;
      if (!initialized || stepped) {
        seekPair(seconds(runtime.last_timestamp_ns) ?? 0, offset, now);
        initialized = true;
      }
      paused = runtime.state === 'paused';
      processed = runtime.last_timestamp_ns;
      const speed = p.requested_speed ?? 1;
      const buffering = pair.some(video => video.seeking || video.readyState < 3);
      const ended = a.ended || b.ended;
      if (runtime.state !== 'running' || held || buffering || ended) {
        pauseBoth();
      } else if (!playError) {
        const correction = videoCorrection(a.currentTime, b.currentTime, offset, speed, now - lastSeek);
        a.playbackRate = speed;
        b.playbackRate = correction.rate;
        if (correction.seek !== null && correction.seek >= 0 && correction.seek < b.duration) {
          lastSeek = now;
          pauseBoth();
          b.currentTime = correction.seek;
        } else if (!playing && pair.some(video => video.paused)) {
          playing = true;
          void Promise.all(pair.map(video => video.play())).catch(error => {
            if (!disposed && error.name !== 'AbortError') {
              playError = true;
              pauseBoth();
              setNotice('Browser blocked native playback. Use Synchronized evidence (JPEG).');
            }
          }).finally(() => { playing = false; });
        }
      }
      if (!playError) setNotice(ended ? 'Raw preview reached the end of the paired footage.'
        : buffering && runtime.state === 'running' ? 'Buffering raw footage…' : '');

      if (now - lastReport >= 1) {
        const counts = pair.map(presented);
        const fps = counts.map((count, index) => {
          const previous = previousCounts[index];
          return count === null || previous === null ? null : Math.max(0, count - previous) / (now - lastReport);
        });
        setMetrics({ time: a.currentTime, error: b.currentTime + offset - a.currentTime, fps });
        previousCounts = counts;
        lastReport = now;
      }
    };
    const timer = window.setInterval(update, 150);
    return () => {
      disposed = true;
      window.clearInterval(timer);
      pauseBoth();
      for (const video of pair) {
        video.removeAttribute('src');
        video.load();
      }
    };
  }, []);

  const processed = seconds(playback.runtime.last_timestamp_ns);
  const lead = metrics && processed !== null ? metrics.time - processed : null;
  return <section className="native-cameras" aria-label="Raw footage preview">
    <p className="source-note">Raw footage preview · sensor failures and AI evidence are shown in Synchronized evidence (JPEG).
      {playback.requested_speed === null && ' Unpaced analysis uses a 1× raw preview.'}</p>
    <div className="camera-grid">
      {(['rgb', 'thermal'] as const).map((name, index) => <section className="panel camera-panel" key={name}>
        <div className="panel-heading"><h2>{name === 'rgb' ? <Camera /> : <Thermometer />}
          {name === 'rgb' ? 'RGB recording' : 'Thermal recording'}</h2>
          <button type="button" onClick={() => {
            const video = (name === 'rgb' ? rgb : thermal).current;
            void video?.requestFullscreen().catch(() => setNotice('Fullscreen unavailable.'));
          }} aria-label={`Fullscreen ${name}`}><Maximize /></button></div>
        <div className="camera-viewport"><video ref={name === 'rgb' ? rgb : thermal}
          muted playsInline preload="auto" aria-label={`${name} raw recording`} /></div>
        <p className="camera-caption">Presented FPS: {metrics?.fps[index]?.toFixed(1) ?? '—'}</p>
      </section>)}
    </div>
    <dl className="camera-caption">
      <div><dt>RGB video time</dt><dd>{textTime(metrics?.time ?? null)}</dd></div>
      <div><dt>Processed mission time</dt><dd>{textTime(processed)}</dd></div>
      <div><dt>Video lead over processing</dt><dd>{textTime(lead)}</dd></div>
      <div><dt>RGB–thermal timeline error</dt><dd>{textTime(metrics?.error ?? null)}</dd></div>
    </dl>
    <p className="source-note">Playback alignment: {playback.runtime.recording_alignment?.synchronization_status}. Capture synchronization is unverified.</p>
    {notice && <p className="notice" role="status">{notice}</p>}
  </section>;
}
