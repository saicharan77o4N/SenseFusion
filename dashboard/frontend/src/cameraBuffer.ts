import { cameraUrl } from './api.ts';
import type { CameraName, Snapshot } from './api.ts';

const MAX_AGE_NS = 500_000_000n;

export function cameraTarget(name: CameraName, cameras: Snapshot['cameras']) {
  const feed = cameras?.feeds[name] ?? null;
  const url = cameraUrl(name, feed);
  if (!cameras || !feed?.frame || !url) return null;
  const frame = feed.frame;
  return {
    url, frame, status: feed.status, decision: BigInt(cameras.decision_timestamp_ns),
    ageLimit: frame.sensor_id === 'ignite_thermal' ? 1_500_000_000n : MAX_AGE_NS,
    retainOnError: frame.sensor_id === 'ignite_thermal' || frame.sensor_id === 'ignite_rgb',
    binding: JSON.stringify([cameras.mission_id, cameras.clock_id, frame.sensor_id,
      frame.content_revision, frame.original_width, frame.original_height]),
  };
}

type Target = NonNullable<ReturnType<typeof cameraTarget>>;
type Load = { target: Target; slot: 0 | 1 };
export type CameraBuffer = {
  target: Target | null;
  shown: Load | null;
  pending: Load | null;
  obsolete: boolean;
  failed: string | null;
};

export const emptyCameraBuffer: CameraBuffer = {
  target: null, shown: null, pending: null, obsolete: false, failed: null,
};

function compatible(image: Target, target: Target | null) {
  if (!target || image.binding !== target.binding) return false;
  const age = target.decision - BigInt(image.frame.aligned_timestamp_ns);
  return age >= 0n && age <= target.ageLimit;
}

function schedule(state: CameraBuffer): CameraBuffer {
  const { target, pending, shown, failed } = state;
  if (!target || pending || target.url === shown?.target.url || target.url === failed) return state;
  return { ...state, pending: { target, slot: shown?.slot === 0 ? 1 : 0 }, obsolete: false };
}

export function updateCameraBuffer(state: CameraBuffer, target: Target | null) {
  const shown = state.shown && compatible(state.shown.target, target) ? state.shown : null;
  const failed = state.failed === target?.url ? state.failed : null;
  const pending = state.pending && compatible(state.pending.target, target) ? state.pending : null;
  return schedule({ ...state, target, shown, failed, pending, obsolete: false });
}

export function settleCameraBuffer(state: CameraBuffer, load: Load, success: boolean) {
  if (state.pending !== load) return state;
  const next = { ...state, pending: null, obsolete: false };
  if (state.obsolete || !compatible(load.target, state.target)) return schedule(next);
  if (success) return schedule({ ...next, shown: load });
  return schedule({ ...next, shown: state.target?.retainOnError ? state.shown : null, failed: load.target.url });
}

export function displayedCamera(state: CameraBuffer, target: Target | null) {
  const shown = state.shown;
  if (!shown || !target || !compatible(shown.target, target)) return null;
  return { ...shown, status: shown.target.url === target.url ? target.status : 'cached' as const };
}
