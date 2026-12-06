import { useEffect, useRef } from 'react';
import {
  AxesHelper, BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, Color, DynamicDrawUsage, GridHelper, Group, LineBasicMaterial,
  LineSegments, Mesh, MeshBasicMaterial, OctahedronGeometry, PerspectiveCamera, Points, PointsMaterial,
  Scene, SphereGeometry, Vector3, WebGLRenderer,
} from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { sceneBounds } from './spatialScene.ts';
import type { SpatialScene, MapAppearance } from './spatialScene.ts';

function dispose(group: Group) {
  group.traverse(node => {
    if (node instanceof Mesh || node instanceof Points || node instanceof LineSegments) {
      node.geometry.dispose();
      const materials = Array.isArray(node.material) ? node.material : [node.material];
      materials.forEach(material => material.dispose());
    }
  });
  group.clear();
}

function updateVertices(object: Points | LineSegments, values: number[]) {
  let position = object.geometry.getAttribute('position') as BufferAttribute | undefined;
  if (!position || position.array.length < values.length) {
    object.geometry.dispose();
    object.geometry = new BufferGeometry();
    const capacity = 3 * 2 ** Math.ceil(Math.log2(Math.max(32, values.length / 3)));
    position = new BufferAttribute(new Float32Array(capacity), 3).setUsage(DynamicDrawUsage);
    object.geometry.setAttribute('position', position);
  }
  position.array.set(values);
  position.needsUpdate = true;
  object.geometry.setDrawRange(0, values.length / 3);
  object.visible = values.length > 0;
}

function pointSprite() {
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 32;
  const ctx = canvas.getContext('2d')!;
  const gradient = ctx.createRadialGradient(16, 16, 0, 16, 16, 16);
  gradient.addColorStop(0, 'rgba(255,255,255,1)');
  gradient.addColorStop(.65, 'rgba(255,255,255,1)');
  gradient.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = gradient; ctx.fillRect(0, 0, 32, 32);
  return new CanvasTexture(canvas);
}

function sceneLayers(group: Group, sprite: CanvasTexture) {
  const clouds = new Map<string, Points<BufferGeometry, PointsMaterial>>();
  const lines = new Map<string, LineSegments<BufferGeometry, LineBasicMaterial>>();
  const marks: Mesh<BufferGeometry, MeshBasicMaterial>[] = [];
  const boxes: Mesh<BufferGeometry, MeshBasicMaterial>[] = [];
  const grid = new GridHelper(1, 24, '#3c515b', '#25353d');
  grid.rotateX(Math.PI / 2);
  const axes = new AxesHelper(1);
  group.add(grid, axes);
  return {
    frame(bounds: ReturnType<typeof sceneBounds>) {
      grid.scale.setScalar(bounds.span * 1.16);
      grid.position.set(bounds.center[0], bounds.center[1], 0);
      axes.scale.setScalar(Math.max(.45, bounds.span / 16));
    },
    update(scene: SpatialScene, appearance: MapAppearance) {
      grid.visible = appearance.grid;
      for (const entry of clouds.values()) entry.visible = false;
      for (const { color, points } of scene.clouds) {
        let object = clouds.get(color);
        if (!object) {
          object = new Points(new BufferGeometry(), new PointsMaterial({
            color, sizeAttenuation: false, map: sprite, transparent: true, alphaTest: .12, depthWrite: false,
          }));
          object.frustumCulled = false;
          clouds.set(color, object);
          group.add(object);
        }
        const history = color === '#5e819d';
        const returns = color === '#b5e0f4' || history;
        object.material.size = returns ? appearance.pointSize * (history ? .8 : 1) : 4;
        object.material.opacity = returns ? appearance.opacity * (history ? .36 : 1) : .95;
        updateVertices(object, points.flat());
      }
      const byColor = new Map<string, number[]>();
      for (const { a, b, color, dashed } of scene.lines) {
        const positions = byColor.get(color) ?? [];
        if (dashed) {
          const d = b.map((value, axis) => value - a[axis]);
          const n = Math.min(48, Math.max(2, Math.ceil(Math.hypot(...d) / .12)));
          for (let i = 0; i < n; i += 2) positions.push(...a.map((v, axis) => v + d[axis] * i / n),
            ...a.map((v, axis) => v + d[axis] * (i + 1) / n));
        } else positions.push(...a, ...b);
        byColor.set(color, positions);
      }
      for (const entry of lines.values()) entry.visible = false;
      for (const [color, positions] of byColor) {
        let object = lines.get(color);
        if (!object) {
          object = new LineSegments(new BufferGeometry(), new LineBasicMaterial({ color }));
          object.frustumCulled = false;
          lines.set(color, object);
          group.add(object);
        }
        updateVertices(object, positions);
      }
      for (const box of boxes) box.visible = false;
      scene.boxes.forEach((box, index) => {
        if (!boxes[index]) {
          boxes[index] = new Mesh(new BoxGeometry(1, 1, 1), new MeshBasicMaterial({ transparent: true, opacity: .58 }));
          group.add(boxes[index]);
        }
        const mesh = boxes[index];
        mesh.material.color.set(box.id.includes('wall') ? '#89aab9' : '#bd9c69');
        mesh.scale.set(box.maximum[0] - box.minimum[0], box.maximum[1] - box.minimum[1], box.maximum[2] - box.minimum[2]);
        mesh.position.set((box.maximum[0] + box.minimum[0]) / 2, (box.maximum[1] + box.minimum[1]) / 2,
          (box.maximum[2] + box.minimum[2]) / 2);
        mesh.visible = true;
      });
      marks.forEach(mark => { mark.visible = false; });
      scene.markers.forEach((marker, index) => {
        const platform = marker.label === 'Platform' || marker.label === 'Drone';
        const slot = 2 * index + Number(platform);
        if (!marks[slot]) {
          marks[slot] = new Mesh(platform ? new OctahedronGeometry(1) : new SphereGeometry(1, 18, 12),
            new MeshBasicMaterial({ transparent: true }));
          group.add(marks[slot]);
        }
        const mesh = marks[slot];
        mesh.material.color.set(marker.color);
        mesh.material.opacity = marker.label ? 1 : .13;
        mesh.material.depthWrite = !!marker.label;
        mesh.position.set(...marker.at);
        mesh.scale.setScalar(marker.radius);
        mesh.visible = true;
      });
    },
  };
}

const hasGeometry = (scene: SpatialScene) =>
  scene.clouds.some(cloud => cloud.points.length > 0) || scene.lines.length > 0 || scene.markers.length > 0 || scene.boxes.length > 0;

export default function Map3D({ scene, appearance, onFailure }: { scene: SpatialScene; appearance: MapAppearance; onFailure(): void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef({ scene, appearance });
  latest.current = { scene, appearance };
  const failure = useRef(onFailure);
  failure.current = onFailure;
  const commands = useRef<{ update(): void; fit(): void; reset(): void; zoom(factor: number): void } | null>(null);
  useEffect(() => {
    const element = canvas.current!;
    let renderer: WebGLRenderer;
    try {
      renderer = new WebGLRenderer({ canvas: element, antialias: true, powerPreference: 'high-performance' });
    } catch {
      failure.current();
      return;
    }
    const sprite = pointSprite();
    const world = new Scene();
    world.background = new Color('#101b22');
    const group = new Group();
    world.add(group);
    const layers = sceneLayers(group, sprite);
    const camera = new PerspectiveCamera(48, 1, .02, 4000);
    camera.up.set(0, 0, 1);
    const controls = new OrbitControls(camera, element);
    controls.minDistance = .25;
    controls.maxDistance = 2000;
    let animation = 0;
    const repaint = () => {
      cancelAnimationFrame(animation);
      animation = requestAnimationFrame(() => renderer.render(world, camera));
    };
    let bounds = sceneBounds(latest.current.scene);
    let autoFramed = hasGeometry(latest.current.scene);
    let userInteracted = false;
    const fit = (target: ReturnType<typeof sceneBounds>) => {
      controls.target.set(...target.center);
      const direction = new Vector3(.65, -.9, 1.05).normalize();
      const half = camera.fov * Math.PI / 360;
      const fov = Math.min(half, Math.atan(Math.tan(half) * camera.aspect));
      camera.position.copy(controls.target).addScaledVector(direction, target.span * .78 / Math.sin(fov));
      controls.update();
      repaint();
    };
    let width = 0, height = 0, pixelRatio = 0;
    const resize = () => {
      const nextWidth = element.clientWidth, nextHeight = element.clientHeight;
      const nextRatio = Math.min(1.5, window.devicePixelRatio);
      if (!nextWidth || !nextHeight || (nextWidth === width && nextHeight === height && nextRatio === pixelRatio)) return;
      width = nextWidth;
      height = nextHeight;
      pixelRatio = nextRatio;
      renderer.setPixelRatio(pixelRatio);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      repaint();
    };
    const markInteracted = () => { userInteracted = true; };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    controls.addEventListener('change', repaint);
    controls.addEventListener('start', markInteracted);
    const contextLost = () => failure.current();
    element.addEventListener('webglcontextlost', contextLost);
    resize();
    fit(bounds);
    layers.frame(bounds);
    commands.current = { update: () => {
        layers.update(latest.current.scene, latest.current.appearance);
        if (!autoFramed && hasGeometry(latest.current.scene)) {
          autoFramed = true;
          bounds = sceneBounds(latest.current.scene);
          layers.frame(bounds);
          if (!userInteracted) fit(bounds);
        }
        repaint();
      },
      fit: () => { const next = sceneBounds(latest.current.scene); layers.frame(next); fit(next); }, reset: () => fit(bounds),
      zoom: factor => {
        userInteracted = true;
        const offset = camera.position.clone().sub(controls.target);
        const distance = Math.max(controls.minDistance, Math.min(controls.maxDistance, offset.length() * factor));
        if (offset.lengthSq() > 0) camera.position.copy(controls.target).add(offset.setLength(distance));
        controls.update(); repaint();
      } };
    commands.current.update();
    return () => {
      commands.current = null;
      observer.disconnect();
      cancelAnimationFrame(animation);
      element.removeEventListener('webglcontextlost', contextLost);
      controls.removeEventListener('change', repaint);
      controls.removeEventListener('start', markInteracted);
      controls.dispose();
      dispose(group);
      sprite.dispose();
      renderer.dispose();
    };
  }, []);
  useEffect(() => { commands.current?.update(); }, [scene, appearance]);
  return <div className="spatial-viewport">
    <canvas ref={canvas} className="map-canvas" aria-label="Interactive 3D map in metres" />
    <div className="map-actions" aria-label="3D map view controls">
      <button type="button" aria-label="Zoom out" onClick={() => commands.current?.zoom(1.25)}>−</button>
      <button type="button" aria-label="Zoom in" onClick={() => commands.current?.zoom(.8)}>+</button>
      <button onClick={() => commands.current?.fit()}>Fit view</button>
      <button onClick={() => commands.current?.reset()}>Reset view</button>
    </div>
  </div>;
}
