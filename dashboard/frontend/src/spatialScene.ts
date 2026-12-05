import type { Vec3 } from './spatial.ts';
export type MapAppearance = { pointSize: number; opacity: number; grid: boolean };
export const defaultMapAppearance: MapAppearance = { pointSize: 2.2, opacity: .85, grid: true };
export type SceneLine = { a: Vec3; b: Vec3; color: string; dashed?: boolean };
export type ScenePoint = { at: Vec3; radius: number; color: string; label?: string };
export type SceneCloud = { points: Vec3[]; color: string; size: number };
export type SceneBox = { id: string; minimum: Vec3; maximum: Vec3 };
export type SpatialScene = { clouds: SceneCloud[]; lines: SceneLine[]; markers: ScenePoint[]; boxes: SceneBox[] };

export function sceneBounds(scene: SpatialScene) {
  const points = [...scene.clouds.flatMap(cloud => cloud.points),
    ...scene.lines.flatMap(line => [line.a, line.b]), ...scene.markers.flatMap(({ at, radius }) => [
      at.map(value => value - radius), at.map(value => value + radius)]),
    ...scene.boxes.flatMap(box => [box.minimum, box.maximum])];
  if (!points.length) return { center: [0, 0, 0] as Vec3, size: [10, 10, 10] as Vec3, span: 10 };
  const lo = [...points[0]], hi = [...points[0]];
  for (const point of points) for (let axis = 0; axis < 3; axis++) {
    lo[axis] = Math.min(lo[axis], point[axis]);
    hi[axis] = Math.max(hi[axis], point[axis]);
  }
  const size = hi.map((value, axis) => value - lo[axis]) as Vec3;
  return { center: lo.map((value, axis) => (value + hi[axis]) / 2) as Vec3, size, span: Math.max(6, ...size) };
}
