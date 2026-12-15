import { Html, Line } from "@react-three/drei";
import { useThree } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import * as THREE from "three";

// The Measure tool (put it inside the <Canvas>): a click or tap on the point cloud picks a point,
// and two points make a length. Dragging still turns the room, so only a press that does not move
// counts as a click. Without a pointer, a "pick" command on `commands` (viewCommands.js: Enter on
// the view, or the page's button) picks the point under the crosshair in the middle of the view
// (the page draws the crosshair); `onMiss` is called when there is none there.
//
// `cloud`   the points on screen ({ positions: Float32Array [x,y,z, ...] }, as PointCloud draws)
// `points`  the picked points so far: [], [start] or [start, end], each [x, y, z]
// `onPoint` called with a newly picked [x, y, z]
// `label`   the text at the middle of the line (the length, worked out by the page)
const COLOR = "#ffd60a";
const CLICK_PX = 6; // a press that moved further than this was a drag
const REACH_PX = window.matchMedia("(pointer: coarse)").matches ? 18 : 10; // how near the click a point must be

export default function Measure({ cloud, points, onPoint, onMiss, label, commands }) {
  const gl = useThree((state) => state.gl);
  const camera = useThree((state) => state.camera);
  // The listeners below are set up once; this always holds the newest cloud and callbacks for them.
  const latest = useRef({ cloud, onPoint, onMiss });
  latest.current = { cloud, onPoint, onMiss };

  useEffect(() => {
    if (!commands) return;
    return commands.listen((command) => {
      if (command.kind !== "pick") return;
      const el = gl.domElement;
      const point = pick(new THREE.Vector2(0, 0), el.getBoundingClientRect().height, camera, latest.current.cloud.positions);
      if (point) latest.current.onPoint(point);
      else latest.current.onMiss?.();
    });
  }, [commands, gl, camera]);

  useEffect(() => {
    const el = gl.domElement;
    const fingers = new Set(); // pointers that are down now
    let press = null; // where the one press started, or null (several fingers: a pinch, not a click)

    const onDown = (e) => {
      fingers.add(e.pointerId);
      press = fingers.size === 1 && e.button === 0 ? [e.clientX, e.clientY] : null;
    };
    const onUp = (e) => {
      fingers.delete(e.pointerId);
      if (!press) return;
      const moved = Math.hypot(e.clientX - press[0], e.clientY - press[1]);
      press = null;
      if (moved > CLICK_PX) return;
      const box = el.getBoundingClientRect();
      const ndc = new THREE.Vector2(((e.clientX - box.left) / box.width) * 2 - 1, -((e.clientY - box.top) / box.height) * 2 + 1);
      const point = pick(ndc, box.height, camera, latest.current.cloud.positions);
      if (point) latest.current.onPoint(point);
    };
    const onCancel = (e) => {
      fingers.delete(e.pointerId);
      press = null;
    };

    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onCancel);
    el.style.cursor = "crosshair";
    return () => {
      el.removeEventListener("pointerdown", onDown);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointercancel", onCancel);
      el.style.cursor = "";
    };
  }, [gl, camera]);

  const [start, end] = points;
  return (
    <>
      {points.map((p, i) => (
        // depthTest off: the dots and the line stay visible through the points in front of them
        <mesh key={i} position={p} renderOrder={10}>
          <sphereGeometry args={[0.045, 16, 12]} />
          <meshBasicMaterial color={COLOR} depthTest={false} transparent />
        </mesh>
      ))}
      {end && (
        <>
          <Line points={[start, end]} color={COLOR} lineWidth={2.5} depthTest={false} renderOrder={10} />
          {label && (
            <Html position={[(start[0] + end[0]) / 2, (start[1] + end[1]) / 2, (start[2] + end[2]) / 2]} center>
              <div className="marker-label measure-label">{label}</div>
            </Html>
          )}
        </>
      )}
    </>
  );
}

// The point of the cloud under a click (`ndc`: where on the view, in normalized device
// coordinates; `height`: the view's height in pixels): of the points within REACH_PX of it on
// screen, the one nearest the viewer (what you see is the front), and among those at about that
// depth the one closest to the click. Goes through every point once, which is fine for one click.
function pick(ndc, height, camera, positions) {
  const raycaster = new THREE.Raycaster();
  raycaster.setFromCamera(ndc, camera);
  const { origin: o, direction: d } = raycaster.ray;
  // how far off the ray a point may be, per unit of distance along it (REACH_PX on screen)
  const reach = (REACH_PX / height) * 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2);

  const near = []; // [index, distance along the ray, how far off it (relative)]
  let front = Infinity;
  for (let i = 0; i < positions.length; i += 3) {
    const x = positions[i] - o.x;
    const y = positions[i + 1] - o.y;
    const z = positions[i + 2] - o.z;
    const along = x * d.x + y * d.y + z * d.z;
    if (along < camera.near) continue; // behind the viewer
    const off = Math.sqrt(Math.max(0, x * x + y * y + z * z - along * along)) / along;
    if (off > reach) continue;
    near.push([i, along, off]);
    if (along < front) front = along;
  }
  let best = null;
  for (const candidate of near) {
    if (candidate[1] > front * 1.05) continue;
    if (!best || candidate[2] < best[2]) best = candidate;
  }
  return best ? [positions[best[0]], positions[best[0] + 1], positions[best[0] + 2]] : null;
}
