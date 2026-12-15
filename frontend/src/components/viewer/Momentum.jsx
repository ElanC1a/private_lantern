import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import * as THREE from "three";
import { liteMode } from "../../utils/motion";
import { DRAG_PER_PX, CALM_OMEGA, MAX_DISTANCE, MIN_DISTANCE, OMEGA, dampingFor, moving, newGlide, push, release, releaseSpeed, step, stop, wheelAmount } from "./momentum";
import { FIRST_PERSON_DISTANCE, angleChange } from "./viewCommands";

// How the view glides (put it inside a <Canvas> with OrbitControls as the default controls, their
// own zoom off: `enableZoom={false}`).
//
// Zoom: the wheel, a trackpad (two fingers, or a pinch), a pinch on a touch screen and a
// middle-button drag. A wheel turn starts the view moving softly, and it glides to a stop
// (momentum.js: a spring in ln(distance), frame-rate independent); quick turns add up. A pinch or
// a drag follows the fingers exactly and glides on a little when let go. The view zooms towards
// the spot under the pointer (between the fingers): that spot stays where it is on screen, so you
// can zoom into a corner without turning to it first.
// With less motion asked for (prefers-reduced-motion) or in lite mode the glides are short: still
// smooth, no long drift.
// The page keeps its scrolling: a wheel over the view zooms only while zooming is allowed (`zoom`:
// not while walking, not in a photo), and a page scroll that runs onto the view goes on scrolling
// the page (the browser says so, or the page moved in the last moment).
// A new `request` (a glide of Walk.jsx: Overview, a tap, the Walk tool) or a photo stops a zoom
// still under way, so it cannot pull the view off where that put it.
//
// Turn and pan: OrbitControls' own damping, set per frame so its glide lasts as long at any frame
// rate (shorter with less motion asked for or in lite mode; momentum.js dampingFor).
//
// The keyboard and the buttons over the view (`commands`, a bus from viewCommands.js: turn, tilt,
// zoom, pan) glide the same way as the wheel: each press moves a goal and the view eases to it
// (momentum.js), presses in quick succession add up. Zooming by key or button goes towards the
// middle of the view. With less motion asked for, or in lite mode, they move the view at once.
const SCROLL_GRACE_MS = 300; // the page scrolled this recently: a wheel over the view scrolls on
const FLOOR = 0; // the floor's height in the viewer (Walk.jsx stands at eye height above it)

export default function Momentum({ zoom = true, request, commands }) {
  const camera = useThree((state) => state.camera);
  const controls = useThree((state) => state.controls);
  const gl = useThree((state) => state.gl);
  const connected = useThree((state) => state.events.connected);
  const invalidate = useThree((state) => state.invalidate);
  const glide = useRef(null);
  glide.current ??= { ...newGlide(), direct: 0, pivot: new THREE.Vector2() }; // direct: moved by fingers since the last frame
  const allowed = useRef(zoom);
  allowed.current = zoom;
  const reduce = useRef(null);
  reduce.current ??= typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;
  const calm = () => Boolean(reduce.current?.matches) || liteMode();
  // The glides of the keys and buttons: turn and tilt (radians of the view's angles), pan (shares
  // of the distance). `eye`: they pivot on the eye (standing in the room), not on the turning point.
  const keyed = useRef(null);
  keyed.current ??= { theta: newGlide(), phi: newGlide(), x: newGlide(), y: newGlide(), eye: false };
  const stopAll = () => {
    stop(glide.current);
    for (const channel of ["theta", "phi", "x", "y"]) stop(keyed.current[channel]);
  };

  useEffect(stopAll, [request]);
  useEffect(() => {
    if (!zoom) stop(glide.current);
  }, [zoom]);

  // The keyboard's and the buttons' commands (viewCommands.js).
  useEffect(() => {
    if (!commands || !controls) return;
    return commands.listen((command) => {
      if (!controls.enabled) return; // in a photo: the photo decides where the view is
      const g = glide.current;
      const k = keyed.current;
      const now = calm();
      if (command.kind === "zoom") {
        if (!allowed.current) return; // walking: you stand in the room
        g.pivot.set(0, 0); // towards the middle of the view
        if (now) dolly(camera, controls, g.pivot, command.amount);
        else {
          g.omega = OMEGA;
          push(g, command.amount, Math.log(Math.max(camera.position.distanceTo(controls.target), 1e-6)));
        }
      } else if (command.kind === "turn" || command.kind === "tilt") {
        const eye = camera.position.distanceTo(controls.target) < FIRST_PERSON_DISTANCE;
        const { theta, phi } = angleChange(command, eye);
        if (now) turn(camera, controls, theta, phi, eye);
        else {
          if (eye !== k.eye) stopAll(); // stepped into the room (or out) since: start afresh
          k.eye = eye;
          for (const c of [k.theta, k.phi]) c.omega = OMEGA;
          if (theta) push(k.theta, theta, 0, -Infinity, Infinity);
          // Tilting stops softly at the limits OrbitControls keeps (not under the floor).
          if (phi) push(k.phi, phi, polar(camera, controls), POLAR_MIN, controls.maxPolarAngle);
        }
      } else if (command.kind === "pan") {
        if (!controls.enablePan) return; // walking
        if (now) pan(camera, controls, command.x, command.y);
        else {
          for (const c of [k.x, k.y]) c.omega = OMEGA;
          push(k.x, command.x, 0, -Infinity, Infinity);
          push(k.y, command.y, 0, -Infinity, Infinity);
        }
      } else return;
      invalidate();
    });
  }, [commands, controls, camera, invalidate]);

  useEffect(() => {
    if (!controls) return;
    const el = connected || gl.domElement; // where OrbitControls listens too
    const g = glide.current;
    const canZoom = () => controls.enabled && allowed.current;
    const logDistance = () => Math.log(Math.max(camera.position.distanceTo(controls.target), 1e-6));
    const pivotAt = (x, y) => {
      const box = el.getBoundingClientRect();
      g.pivot.set(((x - box.left) / box.width) * 2 - 1, -((y - box.top) / box.height) * 2 + 1);
    };
    const begin = () => (g.omega = calm() ? CALM_OMEGA : OMEGA);

    // ----- the wheel (a mouse, or a trackpad: two fingers, or a pinch with ctrlKey) -----
    let pageMoved = -Infinity;
    let lastZoom = -Infinity;
    const onScroll = () => (pageMoved = performance.now());
    const onWheel = (event) => {
      if (!canZoom()) return; // walking, or in a photo: the wheel scrolls the page
      if (!event.cancelable) return; // the browser is already scrolling the page with this gesture
      const now = performance.now();
      // The page was scrolling and the view came under the pointer: keep scrolling the page. A
      // wheel that starts over the view, or once the page stood still for a moment, zooms.
      if (now - pageMoved < SCROLL_GRACE_MS && now - lastZoom > SCROLL_GRACE_MS) return;
      event.preventDefault();
      lastZoom = now;
      pivotAt(event.clientX, event.clientY);
      begin();
      push(g, wheelAmount(event), logDistance());
    };

    // ----- direct gestures: two fingers pinching, a middle-button drag -----
    const touches = new Map(); // pointerId -> [x, y], fingers (and pens) on the view
    let gesture = null; // { kind: "pinch" | "drag", last, total, samples: [[ms, total]] }
    const record = (amount) => {
      const now = performance.now();
      gesture.total += amount;
      gesture.samples.push([now, gesture.total]);
      while (gesture.samples.length > 2 && now - gesture.samples[0][0] > 150) gesture.samples.shift();
      g.direct += amount;
    };
    const end = () => {
      if (!gesture) return;
      const speed = releaseSpeed(gesture.samples, performance.now());
      gesture = null;
      if (!canZoom()) return;
      begin();
      release(g, speed, logDistance());
    };
    const span = () => {
      const [a, b] = [...touches.values()];
      return Math.max(Math.hypot(a[0] - b[0], a[1] - b[1]), 1);
    };
    const middle = () => {
      const [a, b] = [...touches.values()];
      return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    };

    const onDown = (event) => {
      if (event.pointerType === "mouse") {
        if (event.button !== 1 || !canZoom()) return;
        stop(g);
        gesture = { kind: "drag", last: event.clientY, total: 0, samples: [[performance.now(), 0]] };
        pivotAt(event.clientX, event.clientY);
        window.addEventListener("pointermove", onDragMove);
        window.addEventListener("pointerup", onDragUp);
        return;
      }
      touches.set(event.pointerId, [event.clientX, event.clientY]);
      if (gesture?.kind === "pinch" && touches.size !== 2) gesture = null; // a third finger: not a pinch any more
      if (touches.size === 2 && canZoom()) {
        stop(g);
        gesture = { kind: "pinch", last: span(), total: 0, samples: [[performance.now(), 0]] };
        pivotAt(...middle());
      }
    };
    const onMove = (event) => {
      if (!touches.has(event.pointerId)) return;
      touches.set(event.pointerId, [event.clientX, event.clientY]);
      if (gesture?.kind !== "pinch" || touches.size !== 2) return;
      if (!canZoom()) return void (gesture = null);
      const now = span();
      record(Math.log(gesture.last / now)); // fingers apart: closer
      gesture.last = now;
      pivotAt(...middle());
    };
    const onUp = (event) => {
      if (!touches.delete(event.pointerId)) return;
      if (gesture?.kind === "pinch") end();
    };
    const onDragMove = (event) => {
      if (gesture?.kind !== "drag") return;
      if (!canZoom()) return void (gesture = null);
      record((event.clientY - gesture.last) * DRAG_PER_PX); // down: farther
      gesture.last = event.clientY;
    };
    const onDragUp = (event) => {
      if (event.button !== 1) return;
      window.removeEventListener("pointermove", onDragMove);
      window.removeEventListener("pointerup", onDragUp);
      if (gesture?.kind === "drag") end();
    };

    el.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("scroll", onScroll, { passive: true });
    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onUp);
    return () => {
      el.removeEventListener("wheel", onWheel);
      window.removeEventListener("scroll", onScroll);
      el.removeEventListener("pointerdown", onDown);
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointercancel", onUp);
      window.removeEventListener("pointermove", onDragMove);
      window.removeEventListener("pointerup", onDragUp);
    };
  }, [controls, connected, gl, camera]);

  // Before OrbitControls' own update (drei runs it at -1), so it starts from where the zoom left the view.
  useFrame((_, delta) => {
    if (!controls) return;
    controls.dampingFactor = dampingFor(delta, calm());
    const g = glide.current;
    if (!controls.enabled) {
      // in a photo: the photo decides where the view is
      stopAll();
      g.direct = 0;
      return;
    }
    // The keys' and buttons' turn, tilt and pan.
    const k = keyed.current;
    const dt = Math.min(delta, 0.1);
    const theta = moving(k.theta) ? step(k.theta, dt) : 0;
    const phi = moving(k.phi) ? step(k.phi, dt) : 0;
    if (theta || phi) turn(camera, controls, theta, phi, k.eye);
    const x = moving(k.x) ? step(k.x, dt) : 0;
    const y = moving(k.y) ? step(k.y, dt) : 0;
    if (x || y) pan(camera, controls, x, y);
    if (theta || phi || x || y) invalidate();
    let amount = g.direct;
    g.direct = 0;
    if (moving(g)) amount += step(g, Math.min(delta, 0.1));
    if (amount === 0) return;
    dolly(camera, controls, g.pivot, amount);
    invalidate();
  }, -2);

  return null;
}

// The polar angle OrbitControls allows above the room: not quite straight down.
const POLAR_MIN = 0.05;
const offset = new THREE.Vector3();
const spherical = new THREE.Spherical();
const along = new THREE.Vector3();

// The view's polar angle (OrbitControls' phi: 0 straight down on the room, PI/2 level).
function polar(camera, controls) {
  return spherical.setFromVector3(offset.subVectors(camera.position, controls.target)).phi;
}

// Turns the view by `theta` round the vertical and `phi` up or down (the angles of its offset from
// the turning point). Pivots on the turning point (the eye goes round it), or with `eye` on the
// eye itself (the turning point goes round the eye: looking around where you stand). The polar
// angle stays inside what OrbitControls allows.
function turn(camera, controls, theta, phi, eye) {
  offset.subVectors(camera.position, controls.target);
  spherical.setFromVector3(offset);
  spherical.theta += theta;
  spherical.phi = THREE.MathUtils.clamp(spherical.phi + phi, Math.min(POLAR_MIN, spherical.phi), Math.max(controls.maxPolarAngle, spherical.phi));
  spherical.makeSafe();
  offset.setFromSpherical(spherical);
  if (eye) controls.target.copy(camera.position).sub(offset);
  else camera.position.copy(controls.target).add(offset);
}

// Moves the eye and the turning point together across the view: `x` to the right, `y` up, as
// shares of the distance between them (so a press moves as much of the view near or far).
function pan(camera, controls, x, y) {
  const distance = camera.position.distanceTo(controls.target);
  camera.updateMatrixWorld();
  along.setFromMatrixColumn(camera.matrixWorld, 0).multiplyScalar(x * distance);
  camera.position.add(along);
  controls.target.add(along);
  along.setFromMatrixColumn(camera.matrixWorld, 1).multiplyScalar(y * distance);
  camera.position.add(along);
  controls.target.add(along);
}

const ray = new THREE.Raycaster();
const toTarget = new THREE.Vector3();
const spot = new THREE.Vector3();

// Moves the view `amount` in ln(distance) (positive: away) towards the spot under `pivot` (the
// pointer, in normalized device coordinates). Camera and turning point both scale about that spot,
// so the view keeps its direction and the spot stays where it is on screen. The spot is where the
// pointer's ray meets the plane through the turning point across the view, or the floor if the
// ray reaches the floor first (so zooming in never takes the view under the floor).
function dolly(camera, controls, pivot, amount) {
  const p = camera.position;
  const distance = p.distanceTo(controls.target);
  if (distance < 1e-6) return;
  const lo = Math.min(MIN_DISTANCE, distance);
  const hi = Math.max(MAX_DISTANCE, distance);
  const factor = THREE.MathUtils.clamp(distance * Math.exp(amount), lo, hi) / distance;
  if (factor === 1) return;

  camera.updateMatrixWorld();
  ray.setFromCamera(pivot, camera);
  const dir = ray.ray.direction;
  toTarget.subVectors(controls.target, p).divideScalar(distance);
  let along = distance / Math.max(toTarget.dot(dir), 0.2);
  if (p.y > FLOOR && dir.y < 0) along = Math.min(along, (FLOOR - p.y) / dir.y);
  spot.copy(p).addScaledVector(dir, along);

  p.sub(spot).multiplyScalar(factor).add(spot);
  controls.target.sub(spot).multiplyScalar(factor).add(spot);
}
