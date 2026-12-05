import { useEffect, useRef } from 'react';
import {
  AxesHelper, BoxGeometry, BufferGeometry, CanvasTexture, Color, Float32BufferAttribute, GridHelper, Group, LineBasicMaterial,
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

const geometry = (points: number[]) => new BufferGeometry().setAttribute('position', new Float32BufferAttribute(points, 3));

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

function drawScene(group: Group, scene: SpatialScene, appearance: MapAppearance, sprite: CanvasTexture) {
  dispose(group);
  const { center, span } = sceneBounds(scene);
  if (appearance.grid) {
  const grid = new GridHelper(span * 1.16, Math.min(28, Math.ceil(span)), '#3c515b', '#25353d');
  grid.rotateX(Math.PI / 2);
  grid.position.set(center[0], center[1], scene.boxes.length ? Math.min(...scene.boxes.map(box => box.minimum[2])) : 0);
  group.add(grid);
  }
  group.add(new AxesHelper(Math.max(.45, span / 16)));
  for (const layer of scene.clouds) {
    const history = layer.color === '#5e819d';
    const returns = layer.color === '#b5e0f4' || history;
    group.add(new Points(geometry(layer.points.flat()), new PointsMaterial({
      color: layer.color, size: returns ? appearance.pointSize * (history ? .8 : 1) : 4,
      sizeAttenuation: false, map: sprite, transparent: true, alphaTest: .12, depthWrite: false,
      opacity: returns ? appearance.opacity * (history ? .36 : 1) : .95,
    })));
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
  for (const [color, positions] of byColor) group.add(new LineSegments(geometry(positions), new LineBasicMaterial({ color })));
  for (const box of scene.boxes) {
    const [x, y, z] = box.maximum.map((value, axis) => value - box.minimum[axis]);
    const mesh = new Mesh(new BoxGeometry(x, y, z), new MeshBasicMaterial({
      color: box.id.includes('wall') ? '#89aab9' : '#bd9c69', transparent: true, opacity: .58,
    }));
    mesh.position.set(box.minimum[0] + x / 2, box.minimum[1] + y / 2, box.minimum[2] + z / 2);
    group.add(mesh);
  }
  for (const marker of scene.markers) {
    const platform = marker.label === 'Platform' || marker.label === 'Drone';
    const mesh = new Mesh(platform ? new OctahedronGeometry(marker.radius) : new SphereGeometry(marker.radius, 24, 16),
      new MeshBasicMaterial({ color: marker.color, transparent: !marker.label,
        depthWrite: !!marker.label, opacity: marker.label ? 1 : .13 }));
    mesh.position.set(...marker.at);
    group.add(mesh);
    if (platform) {
      const [x, y, z] = marker.at;
      const r = marker.radius * 1.7;
      const arms = geometry([x-r,y-r,z,x+r,y+r,z,x-r,y+r,z,x+r,y-r,z]);
      group.add(new LineSegments(arms, new LineBasicMaterial({ color: marker.color })));
      for (const [dx, dy] of [[-r,-r],[-r,r],[r,-r],[r,r]]) {
        const tip = new Mesh(new SphereGeometry(marker.radius * .24, 8, 6), new MeshBasicMaterial({ color: marker.color }));
        tip.position.set(x+dx,y+dy,z); group.add(tip);
      }
    }
  }
}

const hasGeometry = (scene: SpatialScene) =>
  scene.clouds.some(cloud => cloud.points.length > 0) || scene.lines.length > 0 || scene.markers.length > 0 || scene.boxes.length > 0;

export default function Map3D({ scene, appearance, onFailure }: { scene: SpatialScene; appearance: MapAppearance; onFailure(): void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef({ scene, appearance });
  latest.current = { scene, appearance };
  const commands = useRef<{ update(): void; fit(): void; reset(): void; zoom(factor: number): void } | null>(null);
  useEffect(() => {
    const element = canvas.current!;
    let renderer: WebGLRenderer;
    try {
      renderer = new WebGLRenderer({ canvas: element, antialias: true, powerPreference: 'high-performance' });
    } catch {
      onFailure();
      return;
    }
    const sprite = pointSprite();
    const world = new Scene();
    world.background = new Color('#101b22');
    const group = new Group();
    world.add(group);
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
    const resize = () => {
      if (!element.clientWidth || !element.clientHeight) return;
      renderer.setPixelRatio(Math.min(1.5, window.devicePixelRatio));
      renderer.setSize(element.clientWidth, element.clientHeight, false);
      camera.aspect = element.clientWidth / element.clientHeight;
      camera.updateProjectionMatrix();
      repaint();
    };
    const markInteracted = () => { userInteracted = true; };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    controls.addEventListener('change', repaint);
    controls.addEventListener('start', markInteracted);
    element.addEventListener('webglcontextlost', onFailure);
    resize();
    fit(bounds);
    commands.current = { update: () => {
        drawScene(group, latest.current.scene, latest.current.appearance, sprite);
        if (!autoFramed && hasGeometry(latest.current.scene)) {
          autoFramed = true;
          bounds = sceneBounds(latest.current.scene);
          if (!userInteracted) fit(bounds);
        }
        repaint();
      },
      fit: () => fit(sceneBounds(latest.current.scene)), reset: () => fit(bounds),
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
      element.removeEventListener('webglcontextlost', onFailure);
      controls.removeEventListener('change', repaint);
      controls.removeEventListener('start', markInteracted);
      controls.dispose();
      dispose(group);
      sprite.dispose();
      renderer.dispose();
    };
  }, [onFailure]);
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
