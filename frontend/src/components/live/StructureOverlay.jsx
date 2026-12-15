import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { DOT_COLOUR_GLSL, DOT_CONFIRMED, DOT_SENT, DOT_STYLES, LIVE_DOT_PX } from "../scan/dotStyles";

// COLMAP cameras look along +z with y pointing down; three.js cameras look along -z with y up.
// Turning one into the other is a 180° rotation around x.
const COLMAP_TO_THREE = new THREE.Matrix4().makeScale(1, -1, -1);

// How long a jump of the overlay camera (a new server pose that disagrees with where the
// gyroscope had it) is spread over, and how long points take to fade in or out. Seconds.
const SETTLE = 0.25;
const FADE = 0.4;

// Puts the three.js camera where the phone was when it took `pose` (a frame the live service
// placed in 3D), with the same field of view, so points drawn from there line up with what the
// camera saw then.
//
// `predict(name)` (fix 1), if given, returns how the camera turned since that frame was taken
// (3x3, COLMAP camera axes, from the gyroscope). The camera then stays where the frame was taken
// but looks where the phone looks now, redrawn every screen frame: the points stay on the scene
// while the phone turns, and only walking shows the server's delay.
//
// A new `pose` rarely agrees exactly with where the gyroscope had the camera. Instead of snapping,
// the difference is spread over SETTLE seconds; the gyroscope's own turning stays instant.
function PoseCamera({ pose, predict }) {
  const camera = useThree((state) => state.camera);
  const size = useThree((state) => state.size);
  const invalidate = useThree((state) => state.invalidate);
  const jump = useRef(null); // { q, p, at }: displayed minus new target, when the pose changed
  const shown = useRef(null); // { q, p }: what was on screen last frame
  const target = useMemo(() => ({ q: new THREE.Quaternion(), p: new THREE.Vector3() }), []);

  useLayoutEffect(() => {
    camera.fov = THREE.MathUtils.radToDeg(2 * Math.atan(pose.height / (2 * pose.fy)));
    camera.aspect = size.width / size.height;
    camera.near = 0.01;
    camera.far = 1000;
    camera.updateProjectionMatrix();
    targetOf(pose, predict ? predict(pose.name) : null, target);
    if (shown.current) {
      jump.current = {
        q: shown.current.q.clone().multiply(target.q.clone().invert()),
        p: shown.current.p.clone().sub(target.p),
        at: performance.now(),
      };
    }
    apply(camera, target, jump.current, shown);
    invalidate();
  }, [pose, camera, size, invalidate]);

  useFrame(() => {
    if (!predict && !jump.current) return;
    targetOf(pose, predict ? predict(pose.name) : null, target);
    apply(camera, target, jump.current, shown);
    if (jump.current && performance.now() - jump.current.at > 4000 * SETTLE) jump.current = null;
  });

  return null;
}

const IDENTITY_Q = new THREE.Quaternion();

function apply(camera, target, jump, shown) {
  camera.quaternion.copy(target.q);
  camera.position.copy(target.p);
  if (jump) {
    const w = Math.exp(-(performance.now() - jump.at) / 1000 / SETTLE); // 1 → 0
    camera.quaternion.premultiply(IDENTITY_Q.clone().slerp(jump.q, w));
    camera.position.addScaledVector(jump.p, w);
  }
  camera.updateMatrixWorld();
  shown.current = { q: camera.quaternion.clone(), p: camera.position.clone() };
}

// cam_from_world = [R | t]; turned by D: R' = D R, same camera centre c = -Rᵀ t, so t' = -R' c.
function targetOf(pose, D, out) {
  const m = pose.cam_from_world;
  let R = [0, 1, 2].map((i) => [m[i][0], m[i][1], m[i][2]]);
  const t = [m[0][3], m[1][3], m[2][3]];
  const c = [0, 1, 2].map((j) => -(R[0][j] * t[0] + R[1][j] * t[1] + R[2][j] * t[2]));
  if (D) R = D.map((row) => [0, 1, 2].map((j) => row[0] * R[0][j] + row[1] * R[1][j] + row[2] * R[2][j]));
  const tt = R.map((row) => -(row[0] * c[0] + row[1] * c[1] + row[2] * c[2]));
  const camFromWorld = new THREE.Matrix4().set(...R[0], tt[0], ...R[1], tt[1], ...R[2], tt[2], 0, 0, 0, 1);
  camFromWorld.invert().multiply(COLMAP_TO_THREE).decompose(out.p, out.q, new THREE.Vector3());
}

// The dots look as in the AR scan (components/scan/dotStyles.js): one shader, the state a uniform.
// size: the dot's diameter in CSS pixels (three.js passes the screen's pixel ratio); opacity: the
// fade, times the state's own alpha.
const DOT_VERTEX = `
uniform float size;
uniform float pixelRatio;
void main() {
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  gl_PointSize = size * pixelRatio;
}`;

const DOT_FRAGMENT = `
uniform float state;
uniform float opacity;
${DOT_COLOUR_GLSL}
void main() {
  float r = 2.0 * length(gl_PointCoord - 0.5);
  if (r > 1.0) discard;
  vec4 colour = dotColour(state, r);
  gl_FragColor = vec4(colour.rgb, opacity * colour.a);
}`;

// A set of points in one dot state (DOT_SENT or DOT_CONFIRMED) that fades in when it appears (and
// out, with `leaving`). A fixed size on screen: far points stay visible, near ones do not cover
// the view.
function StructurePoints({ points, state, leaving = false }) {
  const material = useRef(null);
  const born = useRef(performance.now());
  const size = LIVE_DOT_PX * DOT_STYLES[state].scale;
  const geometry = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(points.flat(), 3));
    born.current = performance.now();
    return g;
  }, [points]);
  useEffect(() => () => geometry.dispose(), [geometry]);
  const uniforms = useMemo(() => ({ state: { value: state }, opacity: { value: 0 }, size: { value: size }, pixelRatio: { value: 1 } }), [state, size]);

  useFrame(({ gl }) => {
    if (!material.current) return;
    const { uniforms } = material.current; // the material's own (react-three-fiber copies the prop's)
    uniforms.pixelRatio.value = gl.getPixelRatio();
    const k = Math.min(1, (performance.now() - born.current) / 1000 / FADE);
    uniforms.opacity.value = leaving ? 1 - k : k;
    uniforms.size.value = size * (leaving ? 1 : 0.6 + 0.4 * k); // new points grow into place
  });

  return (
    // Blue (in the model) over green (added since), as the AR dots overlap.
    <points geometry={geometry} renderOrder={state}>
      <shaderMaterial ref={material} vertexShader={DOT_VERTEX} fragmentShader={DOT_FRAGMENT} uniforms={uniforms} transparent depthWrite={false} />
    </points>
  );
}

// The model's points, cross-fading when a rebuild replaces them (a rebuild has its own frame and
// sample of points, so the old set fades out while the new one fades in).
function ModelPoints({ points }) {
  const [old, setOld] = useState(null);
  const current = useRef(points);
  useEffect(() => {
    if (current.current === points) return;
    setOld(current.current);
    current.current = points;
    const timer = setTimeout(() => setOld(null), FADE * 1000);
    return () => clearTimeout(timer);
  }, [points]);
  return (
    <>
      {old && <StructurePoints key="old" points={old} state={DOT_CONFIRMED} leaving />}
      <StructurePoints key={points.length + ":" + (points[0]?.join(",") ?? "")} points={points} state={DOT_CONFIRMED} />
    </>
  );
}

// Points triangulated since the last rebuild: everything already shown stays, the newest batch
// fades in.
function StreamedPoints({ points }) {
  const settledCount = useRef(0);
  const base = points.length < settledCount.current ? 0 : settledCount.current; // a rebuild started over
  const settled = useMemo(() => points.slice(0, base), [points, base]);
  const fresh = useMemo(() => points.slice(base), [points, base]);
  useEffect(() => {
    settledCount.current = points.length;
  }, [points]);
  return (
    <>
      {settled.length > 0 && <StructurePoints points={settled} state={DOT_SENT} />}
      {fresh.length > 0 && <StructurePoints points={fresh} state={DOT_SENT} />}
    </>
  );
}

// Transparent 3D layer on top of the camera image, seen from where the newest placed frame was
// taken (`pose`): the rough model's points (blue, "in the model") and the points triangulated
// since its last rebuild (green, "sent, not in the model yet"), drawn as the AR scan's dots
// (components/scan/dotStyles.js). The path the phone took is on the map (LiveMinimap), not here: drawn from the
// camera it runs at eye height right past the lens and shows as long streaks. Between server
// answers it follows the phone's rotation (gyroscope, `predict`); without a gyroscope it holds
// still until the next answer.
export default function StructureOverlay({ points, newPoints, pose, predict = null }) {
  return (
    // Redrawn every screen frame: the gyroscope, the settling camera and the fades all animate.
    <Canvas className="live-overlay" frameloop="always" gl={{ alpha: true, antialias: true }}>
      <PoseCamera pose={pose} predict={predict} />
      <ModelPoints points={points} />
      <StreamedPoints points={newPoints} />
    </Canvas>
  );
}
