import assert from 'node:assert/strict';
import test from 'node:test';
import { eligibleNativeRgb, nativeFireOverlays, nativeRgbControl, sourceTimes, videoCorrection } from '../src/videoSync.ts';

test('video source times use the acquisition offset in either direction', () => {
  assert.deepEqual(sourceTimes(1, -0.25), { rgb: 1, thermal: 1.25 });
  assert.deepEqual(sourceTimes(0, 0.25), { rgb: 0.25, thermal: 0 });
});

test('small errors are ignored and intermediate errors use bounded rate corrections', () => {
  assert.equal(videoCorrection(2, 2.23, -0.25, 1, 2).rate, 1);
  const late = videoCorrection(2, 2.05, -0.25, 2, 2);
  assert.equal(late.seek, null);
  assert.equal(late.rate, 2.1);
  assert.equal(videoCorrection(2, 2.4, -0.25, 2, 2).rate, 1.9);
});

test('large drift requests a seek only after the cooldown', () => {
  assert.equal(videoCorrection(3, 2, -0.25, 1, 1).seek, null);
  assert.equal(videoCorrection(3, 2, -0.25, 1, 2).seek, 3.25);
});

test('native preview publishes only causal fresh frames and backs off when the decoder leads', () => {
  assert.equal(eligibleNativeRgb(4.1, 4), false);
  assert.equal(eligibleNativeRgb(3.4, 4), false);
  assert.equal(eligibleNativeRgb(3.8, 4), true);
  assert.equal(nativeRgbControl(4.07, 4, 1, 2).pause, true);
  assert.equal(nativeRgbControl(3.2, 4, 1, .4).seek, null);
  assert.equal(nativeRgbControl(3.2, 4, 1, 2).seek, 3.78);
});

test('native IGNITE overlay holds each class for at most half a second of displayed video', () => {
  const history = { width: 1920, height: 1080, samples: [
    { sourceTime: 5, source_timestamp_ns: '5000000000', boxes: [
      { label: 'fire', confidence: .61, bounds: [10, 20, 30, 40] as [number, number, number, number] },
    ] },
    { sourceTime: 5.5, source_timestamp_ns: '5500000000', boxes: [
      { label: 'smoke', confidence: .82, bounds: [30, 40, 50, 60] as [number, number, number, number] },
    ] },
  ] };
  assert.deepEqual(nativeFireOverlays(history, 4.9), []);
  assert.equal(nativeFireOverlays(history, 5)[0].held, false);
  const [held] = nativeFireOverlays(history, 5.3);
  assert.equal(held.held, true);
  assert.equal(held.confidence, .61);
  assert.equal(held.source_timestamp_ns, '5000000000');
  assert.deepEqual(nativeFireOverlays(history, 5.6).map(box => box.label), ['smoke']);
  assert.deepEqual(nativeFireOverlays(history, 6.01), []);
  assert.deepEqual(nativeFireOverlays(undefined, 5.3), []);
});
