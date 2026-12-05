import { useEffect, useMemo } from 'react';
import { Canvas, useThree } from '@react-three/fiber';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { sceneBounds } from './spatialScene.ts';
import type { SceneCloud, SpatialScene } from './spatialScene.ts';

function CameraControls({ initial, onFailure }: { initial: ReturnType<typeof sceneBounds>; onFailure(): void }) {
  const { camera, gl, invalidate } = useThree();
  useEffect(() => {
    const { center: [x, y, z], span } = initial;
    camera.up.set(0, 0, 1);
    camera.position.set(x + span * .62, y - span * .85, z + span * .72);
    const controls = new OrbitControls(camera, gl.domElement);
    controls.target.set(x, y, z);
    const redraw = () => invalidate();
    controls.addEventListener('change', redraw);
    controls.update();
    invalidate();
    return () => {
      controls.removeEventListener('change', redraw);
      controls.dispose();
    };
  }, [camera, gl, initial, invalidate]);
  useEffect(() => {
    gl.domElement.addEventListener('webglcontextlost', onFailure);
    return () => gl.domElement.removeEventListener('webglcontextlost', onFailure);
  }, [gl, onFailure]);
  return null;
}

function Cloud({ layer }: { layer: SceneCloud }) {
  const data = useMemo(() => new Float32Array(layer.points.flat()), [layer.points]);
  return <points>
    <bufferGeometry><bufferAttribute attach="attributes-position" args={[data, 3]} /></bufferGeometry>
    <pointsMaterial color={layer.color} size={layer.size} sizeAttenuation />
  </points>;
}

function Lines({ lines }: { lines: SpatialScene['lines'] }) {
  const batches = useMemo(() => {
    const byColor = new Map<string, number[]>();
    for (const { a, b, color, dashed } of lines) {
      const coords = byColor.get(color) ?? [];
      if (dashed) {
        const length = Math.hypot(...b.map((value, axis) => value - a[axis]));
        const divisions = Math.min(32, Math.max(2, Math.ceil(length / .1)));
        for (let step = 0; step < divisions; step += 2) {
          coords.push(...a.map((value, axis) => value + (b[axis] - value) * step / divisions),
            ...a.map((value, axis) => value + (b[axis] - value) * (step + 1) / divisions));
        }
      } else coords.push(...a, ...b);
      byColor.set(color, coords);
    }
    return [...byColor].map(([color, points]) => [color, new Float32Array(points)] as const);
  }, [lines]);
  return batches.map(([color, buffer]) => <lineSegments key={color}>
    <bufferGeometry><bufferAttribute attach="attributes-position" args={[buffer, 3]} /></bufferGeometry>
    <lineBasicMaterial color={color} />
  </lineSegments>);
}

export default function Map3D({ scene, initial, onFailure }: {
  scene: SpatialScene; initial: ReturnType<typeof sceneBounds>; onFailure(): void;
}) {
  return <Canvas frameloop="demand" dpr={[1, 1.5]} camera={{ fov: 52, near: .02, far: 4000 }}
    fallback={<p>Interactive 3D scene. The 2D map provides a top-down alternative.</p>}>
    <color attach="background" args={['#0e171a']} />
    <axesHelper args={[Math.max(1, initial.span / 8)]} />
    <gridHelper args={[Math.ceil(initial.span), Math.min(30, Math.ceil(initial.span)), '#405a60', '#24383e']}
      rotation={[Math.PI / 2, 0, 0]} position={[initial.center[0], initial.center[1], 0]} />
    <CameraControls initial={initial} onFailure={onFailure} />
    {scene.clouds.map(layer => <Cloud key={layer.color} layer={layer} />)}
    <Lines lines={scene.lines} />
    {scene.boxes.map(box => {
      const size = box.maximum.map((value, axis) => value - box.minimum[axis]) as [number, number, number];
      const position = box.minimum.map((value, axis) => value + size[axis] / 2) as [number, number, number];
      return <mesh key={box.id} position={position}>
        <boxGeometry args={size} /><meshBasicMaterial color="#75949e" transparent opacity={.45} />
      </mesh>;
    })}
    {scene.markers.map((marker, index) => <mesh key={index} position={marker.at}>
      {marker.label === 'Platform' || marker.label === 'Drone'
        ? <octahedronGeometry args={[marker.radius]} />
        : <sphereGeometry args={[marker.radius, 12, 8]} />}
      <meshBasicMaterial color={marker.color} wireframe={marker.label !== 'Platform' && marker.label !== 'Drone'} />
    </mesh>)}
  </Canvas>;
}
