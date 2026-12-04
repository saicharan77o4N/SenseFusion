import assert from 'node:assert/strict';
import test from 'node:test';
import { displayBounds } from '../src/overlayGeometry.ts';

test('original bounds are clipped and scaled independently to rounded JPEG dimensions', () => {
  assert.deepEqual(displayBounds([-5, 50, 100, 250], 200, 200, 99, 100),
    { x: 0, y: 25, width: 49.5, height: 75 });
  assert.equal(displayBounds([201, 0, 210, 20], 200, 200, 99, 100), null);
});
