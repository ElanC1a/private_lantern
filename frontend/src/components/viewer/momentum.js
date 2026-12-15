// The numbers behind the 3D view's zoom (Momentum.jsx), kept apart from three.js and React so
// `node --test scripts/test-momentum.mjs` can check them.
//
// Zoom works in ln(distance from the view to the point it turns about): the same turn of the wheel
// is the same share closer, near or far. A zoom is a glide towards a goal:
//   - `left`  how much of ln(distance) is still to come (goal minus now);
//   - `speed` how fast ln(distance) changes now, per second.
// Each turn of the wheel moves the goal (push); every frame the view follows it as a critically
// damped spring (step): the speed fades in from 0, peaks, and fades out to a stop, never past
// the goal. Turns in quick succession add up, so a fast spin builds speed and glides on. The step
// is the spring's exact solution for the frame's length, so the motion is the same at 30, 60 or
// 120 frames a second.
// A pinch or a middle-button drag moves the view with the fingers (no lag); letting go hands the
// speed it had to the spring (release), which lets it run out without coming back.

// How quickly the spring settles, per second: a wheel notch is 95% there after 0.30 s, 99% after
// 0.41 s (OMEGA); with less motion asked for, or in lite mode, after 0.12 s and 0.17 s (CALM_OMEGA).
export const OMEGA = 16;
export const CALM_OMEGA = 40;

// ln(distance) per pixel of wheel: a mouse notch (100 px) brings the view 15% closer.
export const WHEEL_PER_PX = 0.0016;
// A trackpad pinch arrives as a wheel with ctrlKey (Chrome, Edge, Firefox), in small steps: about
// 1:1 with the fingers.
export const PINCH_PER_PX = 0.01;
// ln(distance) per pixel of a middle-button drag (down = out, as OrbitControls had it).
export const DRAG_PER_PX = 0.005;
// Wheel deltas in lines (Firefox with a mouse: 3 lines a notch) or pages, as pixels.
const LINE_PX = 100 / 3;
const PAGE_PX = 800;
// One event moves at most this much (some mice and drivers send huge deltas).
const MAX_EVENT_PX = 300;
// A released pinch or drag carries on with this share of the speed it had, at most
// MAX_RELEASE_SPEED (ln(distance) per second): at OMEGA it runs out after at most 3 / 16 = 0.19 of
// ln(distance) more, about 1.2 times (a quick pinch that halves the distance in 0.15 s: 1.14 times).
const RELEASE_CARRY = 0.5;
const MAX_RELEASE_SPEED = 3;
// Below these, the glide is over.
const DONE_LEFT = 1e-4;
const DONE_SPEED = 1e-3;

// The view's distance stays between these (viewer units; a room is about 7 wide, the overview
// about 10 away, the camera's far plane 200).
export const MIN_DISTANCE = 0.05;
export const MAX_DISTANCE = 40;

export const newGlide = () => ({ left: 0, speed: 0, omega: OMEGA });

export function stop(glide) {
  glide.left = 0;
  glide.speed = 0;
}

export const moving = (glide) => glide.left !== 0 || glide.speed !== 0;

// How much ln(distance) a wheel event asks for: positive = farther (deltaY > 0, scrolling down).
export function wheelAmount({ deltaY, deltaMode = 0, ctrlKey = false }) {
  const px = deltaY * (deltaMode === 1 ? LINE_PX : deltaMode === 2 ? PAGE_PX : 1);
  const capped = Math.max(-MAX_EVENT_PX, Math.min(MAX_EVENT_PX, px));
  return capped * (ctrlKey ? PINCH_PER_PX : WHEEL_PER_PX);
}

// The goal moves by `amount`. `now` is ln(the distance now): the goal stays within the limits
// (or where it is, if the view is outside them already), so the glide slows into a limit instead
// of hitting it.
export function push(glide, amount, now, lo = Math.log(MIN_DISTANCE), hi = Math.log(MAX_DISTANCE)) {
  const goal = Math.max(Math.min(lo, now), Math.min(Math.max(hi, now), now + glide.left + amount));
  glide.left = goal - now;
  noOvershoot(glide);
}

// Let go of a pinch or drag that was moving at `speed`: it runs out on its own, a falling
// exponential (no spring back), RELEASE_CARRY * `speed / omega` further.
export function release(glide, speed, now, lo = Math.log(MIN_DISTANCE), hi = Math.log(MAX_DISTANCE)) {
  const v = Math.max(-MAX_RELEASE_SPEED, Math.min(MAX_RELEASE_SPEED, RELEASE_CARRY * (speed || 0)));
  glide.speed = v;
  glide.left = 0;
  push(glide, v / glide.omega, now, lo, hi);
}

// One frame of `dt` seconds: returns how much ln(distance) to move now.
// Critically damped spring on the error e = now - goal: e(t) = (e0 + (v0 + w e0) t) e^(-w t).
export function step(glide, dt) {
  if (!moving(glide)) return 0;
  const w = glide.omega;
  const e0 = -glide.left;
  const v0 = glide.speed;
  const b = v0 + w * e0;
  const decay = Math.exp(-w * dt);
  const e1 = (e0 + b * dt) * decay;
  const v1 = (v0 - w * b * dt) * decay;
  let moved = e1 - e0;
  glide.left = -e1;
  glide.speed = v1;
  if (Math.abs(glide.left) < DONE_LEFT && Math.abs(glide.speed) < DONE_SPEED) {
    moved += glide.left; // land exactly on the goal
    stop(glide);
  }
  return moved;
}

// The spring never passes its goal if it is not already heading there faster than `omega` times
// the way left (then e0 and v0 + w e0 have the same sign, and e(t) never crosses 0). That only
// happens when the goal was pulled in (a limit) or when letting go: there the speed is cut.
function noOvershoot(glide) {
  const { left, speed, omega } = glide;
  if (left === 0) {
    if (speed !== 0) glide.speed = 0;
    return;
  }
  if (Math.sign(speed) === Math.sign(left) && Math.abs(speed) > omega * Math.abs(left)) glide.speed = omega * left;
}

// How fast a direct gesture (pinch, drag) was going when it ended: `samples` are [time in ms,
// total ln(distance) moved so far], the newest last. Over the last ~80 ms; 0 if it had stopped
// (no move in the last 60 ms before `at`).
export function releaseSpeed(samples, at) {
  if (samples.length < 2) return 0;
  const [tEnd, end] = samples.at(-1);
  if (at - tEnd > 60) return 0;
  let first = samples[0];
  for (const sample of samples) {
    if (tEnd - sample[0] <= 80) {
      first = sample;
      break;
    }
  }
  const dt = (tEnd - first[0]) / 1000;
  return dt > 0.008 ? (end - first[1]) / dt : 0;
}

// OrbitControls' damping (the glide after a drag that turns or pans the room) is a share per
// frame: 0.05 (drei's default) runs half as long at 120 frames a second as at 60. This is the
// share for a frame of `dt` seconds that gives the same glide in time at any frame rate; `calm`
// (less motion, lite mode) a short one (0.2 a frame at 60).
export function dampingFor(dt, calm = false) {
  const perFrameAt60 = calm ? 0.2 : 0.05;
  return 1 - Math.pow(1 - perFrameAt60, Math.min(Math.max(dt, 0), 0.1) * 60);
}
