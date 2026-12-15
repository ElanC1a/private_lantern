import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import * as THREE from "three";
import { liteMode, reducedMotion } from "../../utils/motion";

// Moving around the room by tapping, made for phones (put it inside a <Canvas> with OrbitControls
// as the default controls).
//
// `request` changes to move the view, smoothly:
//   { kind: "tap", point, normal }  a tapped spot on the surface (SurfaceLayer's onTap):
//                                   on the floor → stand there at eye height, looking the same way;
//                                   on a wall or a thing → step in front of it, looking at it
//   { kind: "overview" }            back above the room, as at the start
//   { kind: "stand" }               down into the room at eye height (the Walk tool starts here)
// While `walking` (the Walk tool), the directions in `held` (a ref to a Set of "forward", "back",
// "left", "right": the keys or buttons held down now, set by the page) move you through the room
// at walking pace, and zooming and panning are off: you are a person there, not a camera. Walking
// starts and stops softly (a short ease in and out, shorter with less motion asked for or in lite
// mode), at the same pace at any frame rate.
// Standing in the room, the controls turn the view about a point just ahead, so dragging looks
// around from where you stand (and up, which the overview does not allow: it would go under the
// floor). `room` = { min: [x,z], max: [x,z], margin, ceiling } (api/viewer.js, roomBox). `eye` is the
// height the photos were taken at (the person filming), which sets every distance; the ceiling
// estimate (from the points, often too low) is only the fallback. `onInside(bool)` is called when
// the view goes down into the room or back out (a tap, the Walk tool, a photo, zooming in), so
// the page can offer the way back above (its Overview button) whatever the room is drawn as.
export const OVERVIEW = { position: [0, 7, 8], target: [0, 0.5, 0] };
const SECONDS = 0.7;
const AHEAD = 0.15; // the turning point, just in front of the eye
// How quickly walking comes up to pace and stops (seconds, the time constant of an exponential
// ease): about 95% after three times this.
const EASE = 0.1;
const CALM_EASE = 0.03;

export default function Walk({ request, room, eye, held, walking = false, onInside }) {
  const camera = useThree((state) => state.camera);
  const controls = useThree((state) => state.controls);
  const move = useRef(null);
  const pace = useRef({ forward: 0, right: 0 }); // the walk now, eased towards the keys held (-1..1 each)
  const wasInside = useRef(false);
  useEffect(() => () => wasInside.current && onInside?.(false), []); // gone (another scan): a new view starts above

  useEffect(() => {
    if (!request || !controls?.enabled) return; // in a photo: the photo decides where the view is
    const height = eye || 0.5 * room.ceiling;
    const goal = request.kind === "overview" ? overview() : request.kind === "stand" ? stand(camera, controls, room, height) : walkTo(request, camera, controls, room, height);
    move.current = { from: [camera.position.clone(), controls.target.clone()], to: goal, t: 0 };
  }, [request]); // only a new request moves the view

  useEffect(() => {
    if (!controls) return;
    controls.enablePan = !walking; // zooming: Momentum.jsx, off while walking too
  }, [controls, walking]);

  useFrame((_, delta) => {
    if (!controls) return;
    const p0 = pace.current;
    if (walking && controls.enabled) {
      const keys = held?.current ?? new Set();
      if (keys.size) move.current = null; // walking takes over from a glide that is still under way
      if (move.current) p0.forward = p0.right = 0; // a glide (a tap) takes over from walking that is slowing down
      if (keys.size || p0.forward || p0.right) {
        const want = { forward: (keys.has("forward") ? 1 : 0) - (keys.has("back") ? 1 : 0), right: (keys.has("right") ? 1 : 0) - (keys.has("left") ? 1 : 0) };
        const k = 1 - Math.exp(-Math.min(delta, 0.1) / (reducedMotion() || liteMode() ? CALM_EASE : EASE));
        p0.forward += (want.forward - p0.forward) * k;
        p0.right += (want.right - p0.right) * k;
        if (!keys.size && Math.abs(p0.forward) < 0.01 && Math.abs(p0.right) < 0.01) p0.forward = p0.right = 0; // stopped
        if (p0.forward || p0.right) walkStep(camera, controls, room, eye || 0.5 * room.ceiling, p0, delta);
      }
    } else p0.forward = p0.right = 0;
    const p = camera.position;
    const m = room.margin;
    const inside = p.x > room.min[0] + m && p.x < room.max[0] - m && p.z > room.min[1] + m && p.z < room.max[1] - m && p.y < Math.max(room.ceiling, 1.4 * (eye || 0));
    controls.maxPolarAngle = inside ? Math.PI - 0.1 : Math.PI / 2 - 0.05;
    if (inside !== wasInside.current) {
      wasInside.current = inside;
      onInside?.(inside);
    }

    const step = move.current;
    if (!step) return;
    step.t = reducedMotion() ? 1 : Math.min(1, step.t + delta / SECONDS); // less motion: there at once
    const e = step.t * step.t * (3 - 2 * step.t); // ease in and out
    camera.position.lerpVectors(step.from[0], step.to[0], e);
    controls.target.lerpVectors(step.from[1], step.to[1], e);
    controls.update();
    if (step.t === 1) move.current = null;
  });
  return null;
}

function overview() {
  return [new THREE.Vector3(...OVERVIEW.position), new THREE.Vector3(...OVERVIEW.target)];
}

// Keeps a spot on the floor inside the room, a little off the walls.
function inRoom(room, eye) {
  const inset = room.margin + 0.15 * eye;
  return {
    clampX: (x) => THREE.MathUtils.clamp(x, room.min[0] + inset, room.max[0] - inset),
    clampZ: (z) => THREE.MathUtils.clamp(z, room.min[1] + inset, room.max[1] - inset),
  };
}

// The way the view looks along the floor (level), as a unit vector.
function heading(camera, controls) {
  const look = new THREE.Vector3().subVectors(controls.target, camera.position).setY(0);
  if (look.lengthSq() < 1e-8) look.set(0, 0, -1);
  return look.normalize();
}

// Down into the room: under the point the view was turning about, at eye height, looking the same way.
function stand(camera, controls, room, eye) {
  const { clampX, clampZ } = inRoom(room, eye);
  const position = new THREE.Vector3(clampX(controls.target.x), eye, clampZ(controls.target.z));
  return [position, position.clone().addScaledVector(heading(camera, controls), AHEAD)];
}

// One frame of walking: `pace` says which ways and how fast (forward, right: -1..1, eased from the
// keys held), `delta` is the seconds since the last frame. The eye height is the yardstick for
// speed (a phone is held at about 1.45 m: about 1.5 m/s at full pace).
function walkStep(camera, controls, room, eye, pace, delta) {
  const forward = heading(camera, controls);
  const right = new THREE.Vector3(-forward.z, 0, forward.x);
  const way = new THREE.Vector3().addScaledVector(forward, pace.forward).addScaledVector(right, pace.right);
  if (way.lengthSq() === 0) return;
  if (way.lengthSq() > 1) way.normalize(); // two keys at once: no faster than one
  way.multiplyScalar(eye * Math.min(delta, 0.1));
  const { clampX, clampZ } = inRoom(room, eye);
  const p = camera.position;
  // what is left of the step after the walls; the turning point moves along, so the view keeps its direction
  const moved = new THREE.Vector3(clampX(p.x + way.x) - p.x, 0, clampZ(p.z + way.z) - p.z);
  p.add(moved);
  controls.target.add(moved);
  controls.update();
}

function walkTo({ point, normal }, camera, controls, room, eye) {
  const { clampX, clampZ } = inRoom(room, eye);

  let position;
  let look;
  if (normal.y > 0.7 && point.y < 0.3 * eye) {
    // The floor: stand on the spot, keep looking the way the view looks now (level).
    position = new THREE.Vector3(clampX(point.x), eye, clampZ(point.z));
    look = new THREE.Vector3().subVectors(controls.target, camera.position).setY(0);
    if (look.lengthSq() < 1e-8) look.set(0, 0, -1);
  } else {
    // A wall or a thing: a step back from it along its facing, at eye height, looking at it.
    const away = new THREE.Vector3(normal.x, 0, normal.z);
    if (away.lengthSq() < 1e-6) away.subVectors(camera.position, point).setY(0); // a table top: from where we look
    away.normalize().multiplyScalar(1.6 * eye); // about 2.5 m: the thing and what is around it
    position = new THREE.Vector3(clampX(point.x + away.x), eye, clampZ(point.z + away.z));
    look = new THREE.Vector3().subVectors(point, position);
  }
  look.normalize();
  return [position, position.clone().addScaledVector(look, AHEAD)];
}
