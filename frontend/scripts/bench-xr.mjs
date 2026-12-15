// What the XR scan page costs the phone per step: replays a simulated 60-second walk through the
// page's real per-frame code (src/components/xr/capture.js: keyframes, sharpness, depth, room
// map, guidance) in Node, which runs the same JavaScript engine as Chrome, and times every step.
//
//   node scripts/bench-xr.mjs              # with depth (phones with the ARCore Depth API)
//   node scripts/bench-xr.mjs --no-depth
//   node scripts/bench-xr.mjs --json       # machine-readable
//
// Not in here, because Node has no GPU or canvas: reading the camera texture back (readPixels),
// JPEG encoding, drawing the points and the minimap, uploading. On a real phone, the capture
// steps' own timings go to the server with the scan (xr/session.json). Phone estimates multiply the desktop times by PHONE_SLOWDOWN, the range of Chrome
// DevTools' CPU throttling presets for mid-tier (4x) and low-end (6x) phones.

import { createCapture } from "../src/components/xr/capture.js";
import { fitLongSide } from "../src/components/xr/geometry.js";

const PHONE_SLOWDOWN = [4, 6];
const SECONDS = 60;
const FPS = 30; // ARCore delivers camera frames at 30 Hz
const ROOM = { lo: [-3.5, 0, -2.8], hi: [3.5, 3.0, 2.8] }; // the seminar room of the demo rooms
const WIDTH = 1280;
const HEIGHT = 960;
const DEPTH_W = 160;
const DEPTH_H = 120;

const args = new Set(process.argv.slice(2));
const withDepth = !args.has("--no-depth");

// A slow walk around the middle of the room looking at the walls, as demo_rooms.camera_path.
function poseAt(t) {
  const a = (2 * Math.PI * t) / SECONDS;
  const position = [0.9 * Math.cos(a), 1.55 + 0.05 * Math.sin(3 * a), 0.9 * Math.sin(a)];
  const yaw = -a + 0.6;
  const pitch = -0.28 + 0.1 * Math.sin(2 * a);
  const forward = [Math.cos(pitch) * Math.sin(yaw), Math.sin(pitch), Math.cos(pitch) * Math.cos(yaw)];
  const right = normalize(cross(forward, [0, 1, 0]));
  const up = cross(right, forward);
  // WebXR: columns are the camera's +x (right), +y (up), +z (backwards), position; column-major.
  return [...right, 0, ...up, 0, ...forward.map((v) => -v), 0, ...position, 1];
}

// Symmetric perspective, 65 degrees across the long side, as a phone's main camera.
const f = 1 / Math.tan((65 * Math.PI) / 360);
const PROJECTION = [f, 0, 0, 0, 0, (f * WIDTH) / HEIGHT, 0, 0, 0, 0, -1.0002, -1, 0, 0, -0.020002, 0];

// Chrome's getDepthInMeters looks up its depth buffer; so does this one (computed outside the clock).
function fakeDepth(matrix) {
  const buffer = new Float32Array(DEPTH_W * DEPTH_H);
  for (let v = 0; v < DEPTH_H; v++) {
    for (let u = 0; u < DEPTH_W; u++) {
      const x = (((2 * (u + 0.5)) / DEPTH_W - 1) / PROJECTION[0]);
      const y = ((1 - (2 * (v + 0.5)) / DEPTH_H) / PROJECTION[5]);
      const dir = [0, 1, 2].map((i) => matrix[i] * x + matrix[4 + i] * y - matrix[8 + i]);
      buffer[v * DEPTH_W + u] = rayBox([matrix[12], matrix[13], matrix[14]], dir);
    }
  }
  return {
    getDepthInMeters(x, y) {
      return buffer[Math.min(DEPTH_H - 1, Math.floor(y * DEPTH_H)) * DEPTH_W + Math.min(DEPTH_W - 1, Math.floor(x * DEPTH_W))];
    },
  };
}

function rayBox(origin, dir) {
  let t = Infinity;
  for (let i = 0; i < 3; i++) {
    if (dir[i] > 0) t = Math.min(t, (ROOM.hi[i] - origin[i]) / dir[i]);
    else if (dir[i] < 0) t = Math.min(t, (ROOM.lo[i] - origin[i]) / dir[i]);
  }
  return t; // dir has camera z = 1, so t is the depth along the view axis
}

// A textured camera image (the sharpness check needs detail), copied like the GPU readback is.
const texture = new Uint8Array(WIDTH * HEIGHT * 4).map((_, i) => (i % 4 === 3 ? 255 : (Math.sin(i * 0.37) * 0.5 + 0.5) * 255));
function readCamera(side) {
  const [w, h] = fitLongSide(Math.min(side, Math.max(WIDTH, HEIGHT)), WIDTH, HEIGHT);
  const out = new Uint8Array(w * h * 4);
  out.set(texture.subarray(0, out.length)); // stands in for readPixels + the row flip
  return { data: out, width: w, height: h };
}

let uploads = 0;
let depthFrames = 0;
const capture = createCapture({
  onKeyframe: (frame) => {
    if (frame.depthFrame) depthFrames++;
    else uploads++;
  },
});
const frames = [];
for (let i = 0; i < SECONDS * FPS; i++) {
  const t = (i * 1000) / FPS;
  const matrix = poseAt(t / 1000);
  frames.push({ time: t, matrix, depth: withDepth ? fakeDepth(matrix) : null });
}

// As the page does around it: the points over the camera rebuilt when the map changed, the
// minimap's snapshot 4 times a second (XrScan.jsx UI_INTERVAL_MS).
let pointsVersion = -1;
let lastUi = -Infinity;
const started = performance.now();
for (const frame of frames) {
  capture.frame({
    time: frame.time,
    tracking: true,
    matrix: frame.matrix,
    projection: PROJECTION,
    viewMatrix: null,
    depth: frame.depth,
    viewport: { x: 0, y: 0, width: WIDTH, height: HEIGHT },
    readCamera,
  });
  if (capture.map.version !== pointsVersion) {
    pointsVersion = capture.map.version;
    const t0 = performance.now();
    capture.map.points();
    capture.record("overlay_points", performance.now() - t0);
  }
  if (frame.time - lastUi >= 250) {
    lastUi = frame.time;
    const t0 = performance.now();
    capture.map.snapshot();
    capture.record("minimap_snapshot", performance.now() - t0);
  }
}
const wall = performance.now() - started;

const timings = capture.timings();
const coverage = capture.map.coverage();
const perSecond = (name) => (timings[name] ? (timings[name].count * timings[name].mean) / SECONDS : 0);
const rows = Object.entries(timings).map(([name, t]) => ({
  step: name,
  per_second: Math.round((t.count / SECONDS) * 10) / 10,
  desktop_ms: t.mean,
  phone_ms: PHONE_SLOWDOWN.map((k) => Math.round(t.mean * k * 10) / 10),
  phone_ms_per_second: PHONE_SLOWDOWN.map((k) => Math.round(perSecond(name) * k * 10) / 10),
}));
const total = Object.keys(timings).reduce((sum, name) => sum + perSecond(name), 0);
const summary = {
  depth: withDepth,
  frames: frames.length,
  keyframes: uploads,
  depth_frames: depthFrames,
  coverage: `${coverage.filmed}/${coverage.total}`,
  desktop_ms_per_second: Math.round(total * 10) / 10,
  phone_ms_per_second: PHONE_SLOWDOWN.map((k) => Math.round(total * k)),
  phone_cpu_share: PHONE_SLOWDOWN.map((k) => `${Math.round((total * k) / 10)}%`),
  wall_ms: Math.round(wall),
};

if (args.has("--json")) {
  console.log(JSON.stringify({ summary, rows }, null, 2));
} else {
  console.log(`${SECONDS} s walk at ${FPS} Hz, ${withDepth ? "with" : "without"} depth: ${uploads} keyframes + ${depthFrames} depth-only frames, ${summary.coverage} sides filmed`);
  console.log("step                calls/s   desktop ms   phone ms (4x-6x)   phone ms per second");
  for (const r of rows) {
    console.log(`${r.step.padEnd(20)}${String(r.per_second).padStart(7)}   ${r.desktop_ms.toFixed(2).padStart(10)}   ${r.phone_ms.join("-").padStart(16)}   ${r.phone_ms_per_second.join("-").padStart(19)}`);
  }
  console.log(`total: ${summary.desktop_ms_per_second} ms of CPU per second here, about ${summary.phone_ms_per_second.join("-")} ms on a phone (${summary.phone_cpu_share.join("-")} of one core)`);
}

function cross(a, b) {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

function normalize(v) {
  const n = Math.hypot(...v);
  return v.map((x) => x / n);
}
