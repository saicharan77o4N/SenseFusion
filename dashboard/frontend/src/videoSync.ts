import type { IgniteRgbOverlayHistory } from './api.ts';

/** Thermal source time plus offset maps to the RGB mission timeline. */
export function sourceTimes(missionTime: number, thermalOffset: number) {
  const rgb = Math.max(0, thermalOffset, missionTime);
  return { rgb, thermal: rgb - thermalOffset };
}

export function videoCorrection(rgb: number, thermal: number, offset: number, speed: number, sinceSeek: number) {
  const error = thermal + offset - rgb;
  const magnitude = Math.abs(error);
  if (magnitude > 0.3 && sinceSeek >= 1.5) {
    return { error, seek: rgb - offset, rate: speed };
  }
  return { error, seek: null, rate: magnitude <= 0.06 ? speed : speed * (error > 0 ? 0.95 : 1.05) };
}

// Browser-decoded RGB is a presentation stream. Never paint past the published
// acquisition frame, even while the private decoder runs ahead.
export function eligibleNativeRgb(mediaTime: number, publishedTime: number) {
  const age = publishedTime - mediaTime;
  return Number.isFinite(age) && age >= -0.000001 && age <= 0.5;
}

export function nativeFireOverlays(history: IgniteRgbOverlayHistory, mediaTime: number) {
  if (!history) return [];
  return ['fire', 'smoke'].flatMap(label => {
    for (let i = history.samples.length - 1; i >= 0; i--) {
      const sample = history.samples[i];
      if (!eligibleNativeRgb(sample.sourceTime, mediaTime)) continue;
      const boxes = sample.boxes.filter(box => box.label === label);
      if (boxes.length) {
        const held = Math.abs(mediaTime - sample.sourceTime) > .000001;
        return boxes.map(box => ({ ...box, held, sourceTime: sample.sourceTime,
          source_timestamp_ns: sample.source_timestamp_ns }));
      }
    }
    return [];
  });
}

export function nativeRgbControl(videoTime: number, publishedTime: number, speed: number, sinceSeek: number) {
  const lag = publishedTime - videoTime;
  if ((lag > .75 || lag < -.35) && sinceSeek >= 1.25)
    return { seek: Math.max(0, publishedTime - .22), pause: true, rate: speed };
  return { seek: null, pause: lag < -.02, rate: speed * (lag > .34 ? 1.12 : lag < .13 ? .85 : 1) };
}
