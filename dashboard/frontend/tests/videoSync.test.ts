import assert from 'node:assert/strict';
import test from 'node:test';
import { sourceTimes, videoCorrection } from '../src/videoSync.ts';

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
