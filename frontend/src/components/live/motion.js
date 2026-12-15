// What the phone's own sensors say about how it moves, for the Live mode. No server involved,
// so it answers at once:
//   - orientation history (device → earth rotation, by time): how far the phone turned since a
//     frame was taken, so the 3D overlay can follow the phone between server answers
//   - turning speed (gyroscope) and whether the user is walking (accelerometer), for the hints
//   - compass heading, for the filmed directions
//
// Conventions (W3C DeviceOrientation): device axes x right, y up along the screen, z out of the
// screen; the event's alpha/beta/gamma give R = Rz(alpha) · Rx(beta) · Ry(gamma), device → earth.
// alpha may be relative (not compass) on some phones: fine, only differences are used.

const HISTORY_MS = 15_000;
const WALK_WINDOW_MS = 2_000;
const WALKING_ACCELERATION = 0.7; // m/s², spread of the acceleration (gravity removed) while stepping

const deg = Math.PI / 180;

export function createMotion() {
  const history = []; // { t, R } with t = Date.now()
  const accelerations = []; // { t, a }
  let rotationSpeed = 0; // deg/s
  let heading = null;
  let supported = false;

  // Both kinds of event: "deviceorientationabsolute" (compass-based, Android) is preferred once
  // it has arrived; "deviceorientation" (relative on some phones, the only one on iPhones) else.
  // Mixing them would make the history jump, so after the first absolute one only those count.
  let absoluteSeen = false;

  function onOrientation(event) {
    if (event.alpha == null || event.beta == null || event.gamma == null) return;
    if (event.type === "deviceorientationabsolute") absoluteSeen = true;
    else if (absoluteSeen) return;
    supported = true;
    const t = Date.now();
    history.push({ t, R: fromEuler(event.alpha, event.beta, event.gamma) });
    while (history.length > 2 && history[0].t < t - HISTORY_MS) history.shift();
    heading = event.webkitCompassHeading ?? (360 - event.alpha) % 360; // relative on some phones: fine for sectors within one scan
  }

  function onMotion(event) {
    const r = event.rotationRate;
    if (r && r.alpha != null) rotationSpeed = Math.hypot(r.alpha, r.beta ?? 0, r.gamma ?? 0);
    const a = event.acceleration;
    if (a && a.x != null) {
      const t = Date.now();
      accelerations.push({ t, a: Math.hypot(a.x, a.y, a.z ?? 0) });
      while (accelerations.length && accelerations[0].t < t - WALK_WINDOW_MS) accelerations.shift();
    }
  }

  window.addEventListener("deviceorientationabsolute", onOrientation);
  window.addEventListener("deviceorientation", onOrientation);
  window.addEventListener("devicemotion", onMotion);

  return {
    get supported() {
      return supported;
    },
    get heading() {
      return heading;
    },
    get tilt() {
      const last = history.at(-1);
      return last ? Math.asin(Math.max(-1, Math.min(1, last.R[2][1]))) / deg : null; // elevation of the device y axis
    },
    /** Degrees per second the phone is turning right now. */
    get rotationSpeed() {
      return rotationSpeed;
    },
    /** Whether the accelerometer shows steps in the last two seconds (or null without one). */
    get walking() {
      if (accelerations.length < 10) return null;
      const mean = accelerations.reduce((s, x) => s + x.a, 0) / accelerations.length;
      const spread = Math.sqrt(accelerations.reduce((s, x) => s + (x.a - mean) ** 2, 0) / accelerations.length);
      return spread > WALKING_ACCELERATION;
    },
    /** Device → earth rotation at time t (nearest sample), or null. */
    at(t) {
      if (!history.length) return null;
      let best = history[0];
      for (const sample of history) if (Math.abs(sample.t - t) < Math.abs(best.t - t)) best = sample;
      return best.R;
    },
    /** Degrees the phone turned between t0 and t1 (null without data). */
    turnedBetween(t0, t1) {
      const a = this.at(t0);
      const b = this.at(t1);
      return a && b ? angle(multiply(transpose(b), a)) / deg : null;
    },
    /** Rotation of the camera between t0 and t1, in COLMAP camera axes (x right, y down, z forward):
     * maps a direction seen by the camera at t0 to the same direction seen at t1. Identity
     * without data, so the overlay then behaves as before. */
    cameraDelta(t0, t1) {
      const a = this.at(t0);
      const b = this.at(t1);
      if (!a || !b) return IDENTITY;
      const device = multiply(transpose(b), a); // device axes at t0 → device axes at t1
      const C = cameraFromDevice(screenAngle());
      return multiply(multiply(C, device), transpose(C));
    },
    stop() {
      window.removeEventListener("deviceorientationabsolute", onOrientation);
      window.removeEventListener("deviceorientation", onOrientation);
      window.removeEventListener("devicemotion", onMotion);
    },
  };
}

// ---------- small 3x3 rotation helpers ----------

const IDENTITY = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
];

export function fromEuler(alpha, beta, gamma) {
  return multiply(multiply(rotZ(alpha * deg), rotX(beta * deg)), rotY(gamma * deg));
}

// The back camera looks out of the back of the phone (−z of the device), and its image is
// upright on the screen. Screen axes are the device axes turned by the screen orientation angle;
// the camera has x right, y down, z forward: C = diag(1, −1, −1) · Rz(angle).
export function cameraFromDevice(screenDegrees) {
  return multiply(
    [
      [1, 0, 0],
      [0, -1, 0],
      [0, 0, -1],
    ],
    rotZ(screenDegrees * deg),
  );
}

function screenAngle() {
  return screen.orientation?.angle ?? window.orientation ?? 0;
}

function rotX(a) {
  const c = Math.cos(a);
  const s = Math.sin(a);
  return [
    [1, 0, 0],
    [0, c, -s],
    [0, s, c],
  ];
}

function rotY(a) {
  const c = Math.cos(a);
  const s = Math.sin(a);
  return [
    [c, 0, s],
    [0, 1, 0],
    [-s, 0, c],
  ];
}

function rotZ(a) {
  const c = Math.cos(a);
  const s = Math.sin(a);
  return [
    [c, -s, 0],
    [s, c, 0],
    [0, 0, 1],
  ];
}

export function multiply(a, b) {
  return a.map((row) => [0, 1, 2].map((j) => row[0] * b[0][j] + row[1] * b[1][j] + row[2] * b[2][j]));
}

export function transpose(m) {
  return [0, 1, 2].map((i) => [m[0][i], m[1][i], m[2][i]]);
}

function angle(R) {
  return Math.acos(Math.max(-1, Math.min(1, (R[0][0] + R[1][1] + R[2][2] - 1) / 2)));
}
