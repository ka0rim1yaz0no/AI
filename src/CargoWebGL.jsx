import { Suspense, useEffect, useLayoutEffect, useRef } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei/core/Gltf.js';
import { EffectComposer, ToneMapping } from '@react-three/postprocessing';
import { ToneMappingMode } from 'postprocessing';
import { AgXToneMapping, MathUtils, PCFShadowMap, PMREMGenerator } from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const asset = '/models/AISSISTLY-container.glb';
const finePointer = () => matchMedia('(hover: hover) and (pointer: fine)').matches;

function Container({ visible, pointer, onReady, onFail }) {
  const { scene } = useGLTF(asset, false, false);
  const { camera, gl, scene: studio, size, invalidate } = useThree();
  const group = useRef(null);
  const elapsed = useRef(0);
  const notified = useRef(false);

  useLayoutEffect(() => {
    const room = new RoomEnvironment();
    const generator = new PMREMGenerator(gl);
    const reflection = generator.fromScene(room, 0.04, 0.1, 60, { size: 32 });
    studio.environment = reflection.texture;
    studio.environmentIntensity = 0.35;
    scene.traverse(part => {
      if (part.isMesh) { part.castShadow = true; part.receiveShadow = true; }
    });
    room.dispose();
    generator.dispose();
    return () => { studio.environment = null; reflection.dispose(); };
  }, [scene, studio, gl]);

  useLayoutEffect(() => {
    camera.zoom = Math.min(size.width / 7.24, size.height / 4.535);
    camera.lookAt(0, 0, 0);
    camera.updateProjectionMatrix();
    invalidate();
  }, [camera, size.width, size.height, invalidate]);

  useEffect(() => {
    const canvas = gl.domElement;
    canvas.addEventListener('webglcontextlost', onFail);
    return () => canvas.removeEventListener('webglcontextlost', onFail);
  }, [gl, onFail]);

  useEffect(() => {
    if (!visible) return;
    invalidate();
    const ticker = setInterval(invalidate, 1000 / 30);
    return () => clearInterval(ticker);
  }, [invalidate, visible]);

  useFrame((_, dt) => {
    const step = Math.min(dt, 1 / 20);
    elapsed.current += step;
    const target = pointer.current;
    const yaw = Math.sin(elapsed.current * 0.34) * 0.105 + target.x * 0.095;
    group.current.rotation.y = MathUtils.damp(group.current.rotation.y, yaw, 4, step);
    group.current.rotation.x = MathUtils.damp(group.current.rotation.x, target.y * 0.032, 4, step);
    if (!notified.current) {
      notified.current = true;
      onReady();
    }
  });

  return <group ref={group}><primitive object={scene} dispose={null} /></group>;
}

export default function CargoWebGL(props) {
  const desktop = finePointer();
  return (
    <Canvas orthographic frameloop="demand" dpr={[1, desktop ? 1.5 : 1.25]}
      shadows={desktop ? { type: PCFShadowMap } : false}
      camera={{ position: [8.6, 6.4, 13], near: 0.1, far: 60 }}
      gl={{ alpha: true, antialias: true, powerPreference: 'low-power' }}
      onCreated={({ gl }) => { gl.setClearColor(0, 0); gl.toneMapping = AgXToneMapping; }}>
      <hemisphereLight args={['#fff5e8', '#90a0b6', 0.8]} />
      <directionalLight position={[-4, 7, 5]} intensity={2.9} color="#fff0de"
        castShadow={desktop} shadow-mapSize={[1024, 1024]} shadow-normalBias={0.008}
        shadow-camera-near={0.1} shadow-camera-far={18} />
      <directionalLight position={[6, 3, 2]} intensity={0.8} color="#dfebff" />
      <directionalLight position={[1, 6, -4]} intensity={1.1} color="#ffd6a9" />
      <Suspense fallback={null}><Container {...props} /></Suspense>
      {desktop && <EffectComposer multisampling={2} enableNormalPass={false}>
        <ToneMapping mode={ToneMappingMode.AGX} />
      </EffectComposer>}
    </Canvas>
  );
}
