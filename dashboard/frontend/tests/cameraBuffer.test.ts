import assert from 'node:assert/strict';
import test from 'node:test';
import { cameraTarget, displayedCamera, emptyCameraBuffer, settleCameraBuffer, updateCameraBuffer } from '../src/cameraBuffer.ts';
import type { Snapshot } from '../src/api.ts';

function target(index: number, clock = 'run', content_revision = '', decision = index * 100_000_000) {
  const time = String(index * 100_000_000);
  const cameras: Snapshot['cameras'] = {
    mission_id: 'fire', clock_id: clock, decision_timestamp_ns: String(decision), refresh_after_ns: null,
    feeds: {
      rgb: { status: 'current', frame: { token: index.toString(16).padStart(32, '0'),
        sensor_id: 'rgb', frame_index: index, source_timestamp_ns: time, source_timestamp_seconds: index / 10,
        aligned_timestamp_ns: time, content_revision, original_width: 1920, original_height: 1080,
        display_width: 640, display_height: 360, overlays: [] } },
      thermal: { status: 'unavailable', frame: null },
    },
  };
  return cameraTarget('rgb', cameras)!;
}

function showingFirst() {
  const first = updateCameraBuffer(emptyCameraBuffer, target(1));
  return settleCameraBuffer(first, first.pending!, true);
}

test('continuous swaps retain decoded pixels and provenance until the other slot is ready', () => {
  let state = showingFirst();
  for (const index of [2, 3, 4]) {
    const next = target(index);
    state = updateCameraBuffer(state, next);
    assert.equal(displayedCamera(state, next)?.status, 'cached');
    assert.equal(displayedCamera(state, next)?.target.frame.frame_index, index - 1);
    assert.notEqual(state.shown?.slot, state.pending?.slot);
    state = settleCameraBuffer(state, state.pending!, true);
    assert.equal(displayedCamera(state, next)?.status, 'current');
    assert.equal(displayedCamera(state, next)?.target.frame.frame_index, index);
  }
});

test('a slow decode completes while rapid updates coalesce into one latest request', () => {
  const observed = updateCameraBuffer(showingFirst(), target(2));
  const request = observed.pending!;
  let state = updateCameraBuffer(observed, target(3));
  state = updateCameraBuffer(state, target(4));
  assert.equal(state.pending, request);
  assert.equal(displayedCamera(state, target(4))?.target.frame.frame_index, 1);
  state = settleCameraBuffer(state, request, true);
  assert.equal(displayedCamera(state, target(4))?.target.frame.frame_index, 2);
  assert.equal(displayedCamera(state, target(4))?.status, 'cached');
  assert.equal(state.pending?.target.frame.frame_index, 4);
  const newest = settleCameraBuffer(state, state.pending!, true);
  assert.equal(settleCameraBuffer(newest, request, true), newest);
});

test('sensor loss or blackout clears the image and invalidates a decode even after recovery', () => {
  const initial = updateCameraBuffer(showingFirst(), target(2));
  const request = initial.pending!;
  const off = updateCameraBuffer(initial, null);
  assert.equal(off.shown, null);
  const recovered = updateCameraBuffer(off, target(3));
  const settled = settleCameraBuffer(recovered, request, true);
  assert.equal(settled.shown, null);
  assert.equal(settled.pending?.target.frame.frame_index, 3);
});

test('new clocks, revisions and age expiry hide incompatible imagery before the next load', () => {
  const shown = showingFirst();
  for (const next of [target(2, 'another-run'), target(2, 'run', '|rgb:blur:1'), target(7)]) {
    assert.equal(displayedCamera(shown, next), null);
    assert.equal(updateCameraBuffer(shown, next).shown, null);
  }
});

test('a transfer or decode failure clears retained footage without retrying the failed token', () => {
  const next = target(2);
  const waiting = updateCameraBuffer(showingFirst(), next);
  const failed = settleCameraBuffer(waiting, waiting.pending!, false);
  assert.equal(failed.shown, null);
  assert.equal(failed.pending, null);
  assert.equal(updateCameraBuffer(failed, next).pending, null);
  assert.ok(updateCameraBuffer(failed, target(3)).pending);
});

test('IGNITE retains a healthy thermal sample and preserves it on a replacement decode failure', () => {
  const first = { ...target(1), ageLimit: 1_500_000_000n, retainOnError: true };
  let state = updateCameraBuffer(emptyCameraBuffer, first);
  state = settleCameraBuffer(state, state.pending!, true);
  const held = { ...first, decision: 1_100_000_000n };
  assert.equal(displayedCamera(state, held)?.target, first);
  const next = { ...target(11), ageLimit: first.ageLimit, retainOnError: true };
  state = updateCameraBuffer(state, next);
  state = settleCameraBuffer(state, state.pending!, false);
  assert.equal(displayedCamera(state, next)?.target, first);
  assert.equal(displayedCamera(state, { ...next, decision: 1_600_000_001n }), null);
  assert.equal(displayedCamera(updateCameraBuffer(state, null), null), null);
});
