import { translate } from "../../i18n";
// Which WebXR frames become keyframes (uploaded with their pose), decided on the phone for every
// tracked frame. Plain JavaScript without the DOM, so scripts/bench-xr.mjs can time it in Node.
//
// The Live mode (components/live/frameGate.js) has to guess from the gyroscope and the image
// whether a frame shows something new. Here WebXR says exactly where the camera is, so a frame is
// kept when
//   - tracking is good (WebXR did not just guess the position),
//   - the phone moves slowly enough not to blur (turn speed, walking speed, from the poses),
//   - the image is sharp and has texture (sharpness from a 160 px copy, as frameGate.js); a
//     view without texture (a blank wall) is still kept when the phone has depth, as a depth-only
//     keyframe: the server cannot match features on it, but fuses its depth,
//   - no keyframe so far was taken from about the same place looking about the same way:
//     closer than MIN_BASELINE and less than MIN_ANGLE apart counts as the same view,
//   - and at least MIN_INTERVAL_MS after the last one.
// So standing still sends nothing, and filming the same wall twice from the same spot sends it once.

// Looser since 8 Dec 2026 (were 250 ms, 0.2 m, 8°, 60°/s, 0.8 m/s, 0.55, 12, 400): more photos,
// so more of what the phone sees turns green, at the cost of more SIFT and matching on the server.
export const KEYFRAME_DEFAULTS = {
  minIntervalMs: 125, // every keyframe check (capture.js checkMs) may keep one
  minBaseline: 0.12, // metres between two views of the same thing
  minAngle: 5, // degrees between two views from the same place (a phone sees ~65°: plenty of overlap)
  maxTurnSpeed: 90, // deg/s; faster blurs
  maxWalkSpeed: 1.0, // m/s
  blurRatio: 0.4, // of the recent sharp frames' median
  minTexture: 10, // sharpness below this is a blank surface (same scale as frameGate.js)
  maxKeyframes: 800, // with capture.js maxDepthFrames (1200) under the server's 2000 frames per scan
  onlyTurningDegrees: 60, // turned this much in the last seconds while walking less than...
  onlyTurningMetres: 0.25, // ...this: hint to take steps
};

// matrix: XRView.transform.matrix (16 numbers, column-major, world from camera, camera looks down -z).
export function poseOf(matrix) {
  return {
    position: [matrix[12], matrix[13], matrix[14]],
    forward: [-matrix[8], -matrix[9], -matrix[10]],
  };
}

export function createKeyframeSelector(options = {}) {
  const o = { ...KEYFRAME_DEFAULTS, ...options };
  const keyframes = []; // { t, position, forward }
  const recent = []; // { t, position, forward } of every checked frame, last few seconds
  const sharpRecent = [];
  let last = null;
  const cosMin = Math.cos((o.minAngle * Math.PI) / 180);

  return {
    keyframes,
    /** frame: { t (ms), matrix, tracking (bool), sharpness (number or null), depth (bool: the
     * phone has depth for it) }. Returns { keep, depthOnly, steady, hint, stats } with hint
     * { code, message, level } or null; depthOnly: kept for its depth alone (no texture); steady:
     * tracking good, slow and sharp enough to keep (whether or not the view is new). */
    check({ t, matrix, tracking, sharpness = null, depth = false }) {
      const pose = poseOf(matrix);
      const stats = motion(last, { t, ...pose });
      last = { t, ...pose };
      recent.push(last);
      while (recent.length && recent[0].t < t - 5000) recent.shift();

      const blank = sharpness != null && sharpness < o.minTexture; // too little texture to judge blur either
      let problem = null;
      if (!tracking) problem = { code: "tracking", message: translate("recording.hint.tracking"), level: "warn" };
      else if (stats.turnSpeed > o.maxTurnSpeed) problem = { code: "too_fast", message: translate("recording.hint.tooFast"), level: "warn" };
      else if (stats.walkSpeed > o.maxWalkSpeed) problem = { code: "too_fast_walk", message: translate("recording.hint.walkSlower"), level: "warn" };
      else if (blank && !depth) problem = { code: "blank", message: translate("recording.hint.blankXr"), level: "warn" };
      else if (!blank && sharpness != null && sharpRecent.length >= 5 && sharpness < o.blurRatio * median(sharpRecent)) problem = { code: "blurry", message: translate("recording.hint.blurry"), level: "warn" };
      if (!problem && sharpness != null && !blank) {
        sharpRecent.push(sharpness);
        if (sharpRecent.length > 30) sharpRecent.shift();
      }

      const since = keyframes.length ? t - keyframes[keyframes.length - 1].t : Infinity;
      const isNew = !problem && since >= o.minIntervalMs && keyframes.length < o.maxKeyframes && novel(keyframes, pose, o.minBaseline, cosMin);
      if (isNew) keyframes.push({ t, ...pose });
      const hint = problem ?? onlyTurning(recent, o);
      return { keep: isNew, depthOnly: isNew && blank, steady: !problem, hint, stats };
    },
  };
}

// A view is new unless some keyframe is both near (minBaseline) and looking the same way (minAngle).
function novel(keyframes, pose, minBaseline, cosMin) {
  const [x, y, z] = pose.position;
  const [fx, fy, fz] = pose.forward;
  const near2 = minBaseline * minBaseline;
  for (let i = keyframes.length - 1; i >= 0; i--) {
    const k = keyframes[i];
    const dx = k.position[0] - x;
    const dy = k.position[1] - y;
    const dz = k.position[2] - z;
    if (dx * dx + dy * dy + dz * dz < near2 && k.forward[0] * fx + k.forward[1] * fy + k.forward[2] * fz > cosMin) return false;
  }
  return true;
}

function motion(previous, current) {
  if (!previous || current.t <= previous.t) return { turnSpeed: 0, walkSpeed: 0 };
  const dt = (current.t - previous.t) / 1000;
  const dot = clamp(dot3(previous.forward, current.forward), -1, 1);
  return {
    turnSpeed: (Math.acos(dot) * 180) / Math.PI / dt,
    walkSpeed: Math.hypot(...current.position.map((v, i) => v - previous.position[i])) / dt,
  };
}

// Turning on the spot gives no parallax: the server cannot triangulate what only one place saw.
function onlyTurning(recent, o) {
  if (recent.length < 10) return null;
  let turned = 0;
  for (let i = 1; i < recent.length; i++) turned += (Math.acos(clamp(dot3(recent[i - 1].forward, recent[i].forward), -1, 1)) * 180) / Math.PI;
  const first = recent[0].position;
  let farthest = 0;
  for (const r of recent) farthest = Math.max(farthest, Math.hypot(r.position[0] - first[0], r.position[2] - first[2]));
  return turned > o.onlyTurningDegrees && farthest < o.onlyTurningMetres
    ? { code: "turning_only", message: translate("recording.hint.turningOnly"), level: "info" }
    : null;
}

const dot3 = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function median(values) {
  const s = [...values].sort((a, b) => a - b);
  return s[s.length >> 1];
}
