// The AR overlay's occlusion test (src/components/xr/occlusion.js): dots behind a real object are
// hidden, everything uncertain shows. Runs the shader's test in JavaScript (dotVisibility) on a
// synthetic view: a wall 3 m away and a box 1.5 m away in front of part of it, seen by a portrait
// phone whose depth buffer is landscape (turned by normDepthBufferFromNormView), as ARCore's is.
// The depth buffer is filled by casting a ray through each depth texel, back through the inverse
// of that transform, so a wrong turn or flip in the shader's maths moves the box and fails here.
//
//   node --test scripts/test-xr-occlusion.mjs

import assert from "node:assert/strict";
import { test } from "node:test";
import { depthTexture, dotVisibility } from "../src/components/xr/occlusion.js";

const NEAR = 0.1;
const FAR = 100;
const WALL = 3; // metres along the view axis
const BOX = { depth: 1.5, x: [-0.1, 0.3], y: [-0.4, 0.2] }; // camera space, off-centre on purpose (the view is ±0.43 m wide there)

function perspective(fovY, aspect, offsetX = 0.02) {
  const f = 1 / Math.tan(fovY / 2);
  const p = new Float32Array(16);
  p[0] = f / aspect;
  p[5] = f;
  p[8] = offsetX; // an off-centre lens, as phones have
  p[10] = -(FAR + NEAR) / (FAR - NEAR);
  p[11] = -1;
  p[14] = (-2 * FAR * NEAR) / (FAR - NEAR);
  return p;
}

// World from camera: turned `yaw` about y, at `position`; and its inverse (camera from world).
function pose(yaw, position) {
  const c = Math.cos(yaw);
  const s = Math.sin(yaw);
  const world = new Float32Array([c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, ...position, 1]);
  const view = new Float32Array(16);
  // Inverse of a rotation + translation: Rᵀ, -Rᵀ t.
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) view[4 * j + i] = world[4 * i + j];
  for (let i = 0; i < 3; i++) view[12 + i] = -(view[i] * position[0] + view[4 + i] * position[1] + view[8 + i] * position[2]);
  view[15] = 1;
  return { world, view };
}

const apply = (m, [x, y, z]) => [m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13], m[2] * x + m[6] * y + m[10] * z + m[14]];

// Portrait view, landscape depth buffer: depth (u, v) = (nv, 1 - nu), a quarter turn. `cover`
// < 1: the buffer covers only the middle `cover` of the view in each direction.
function uvTransform(cover = 1) {
  const m = new Float32Array(16);
  const k = 1 / cover;
  const off = (1 - k) / 2;
  m[1] = -k; // v from nu
  m[4] = k; // u from nv
  m[12] = off;
  m[13] = 1 - off;
  m[10] = 1;
  m[15] = 1;
  return m;
}

// Depth along the view axis seen through normalized view coordinates (nu, nv): the box, else the wall.
function sceneDepth(nu, nv, projection) {
  const ndcX = 2 * nu - 1;
  const ndcY = 1 - 2 * nv;
  const ax = (ndcX + projection[8]) / projection[0]; // x / depth
  const ay = (ndcY + projection[9]) / projection[5];
  const bx = ax * BOX.depth;
  const by = ay * BOX.depth;
  if (bx >= BOX.x[0] && bx <= BOX.x[1] && by >= BOX.y[0] && by <= BOX.y[1]) return BOX.depth;
  return WALL;
}

// A fake XRCPUDepthInformation: width x height buffer filled by ray casting through each texel.
function fakeDepth({ width = 160, height = 90, format = "luminance-alpha", cover = 1, projection, holes = () => false }) {
  const m = uvTransform(cover);
  // Inverse of the 2D affine part: depth (u, v) → view (nu, nv).
  const det = m[0] * m[5] - m[4] * m[1];
  const toView = (u, v) => {
    const du = u - m[12];
    const dv = v - m[13];
    return [(m[5] * du - m[4] * dv) / det, (-m[1] * du + m[0] * dv) / det];
  };
  const metres = new Float32Array(width * height);
  for (let j = 0; j < height; j++)
    for (let i = 0; i < width; i++) {
      const [nu, nv] = toView((i + 0.5) / width, (j + 0.5) / height);
      metres[j * width + i] = holes(nu, nv) ? 0 : sceneDepth(nu, nv, projection);
    }
  const rawValueToMeters = format === "float32" ? 1 : 0.001;
  const data = format === "float32" ? metres.buffer : Uint16Array.from(metres, (d) => Math.round(d * 1000)).buffer;
  return { width, height, data, rawValueToMeters, normDepthBufferFromNormView: { matrix: m } };
}

const projection = perspective((60 * Math.PI) / 180, 0.5);
const { world, view } = pose(0.5, [1, 1.5, 2]);
// A world point at camera-space (x, y, -depth).
const at = (x, y, depth) => apply(world, [x, y, -depth]);
// A camera-space point seen at normalized view (nu, nv) at this depth.
function seenAt(nu, nv, depth) {
  const ax = (2 * nu - 1 + projection[8]) / projection[0];
  const ay = (1 - 2 * nv + projection[9]) / projection[5];
  return at(ax * depth, ay * depth, depth);
}

const tex = depthTexture(fakeDepth({ projection }));
const shown = (p, t = tex, o) => dotVisibility(p, view, projection, t, o) === 1;

test("the fake depth is readable in both formats", () => {
  assert.ok(tex);
  assert.equal(tex.bytes.length, 2 * 160 * 90);
  const f = depthTexture(fakeDepth({ projection, format: "float32" }));
  assert.equal(f.scale, 0.001);
  assert.deepEqual(Array.from(f.bytes), Array.from(tex.bytes)); // float32 is turned into the same millimetres
});

test("a wall dot behind the box is hidden, one beside it shows", () => {
  assert.ok(!shown(at(0.2 * 2, -0.1 * 2, WALL))); // straight behind the box's middle
  assert.ok(!shown(at(0.25 * 2, 0.15 * 2, WALL))); // behind its top-right corner
  assert.ok(shown(at(0.35 * 2, 0, WALL))); // right of it
  assert.ok(shown(at(-0.4 * 2, 0, WALL))); // left of the box
  assert.ok(shown(at(0.2 * 2, 0.5 * 2, WALL))); // above it (the box's top is at 0.2, not 0.4)
  assert.ok(shown(at(0.2 * 2, -0.7 * 2, WALL))); // below it
});

test("the box is off-centre: a flipped or turned lookup would get these wrong", () => {
  // Mirror images of hidden dots (x and y negated) lie beside the box.
  assert.ok(!shown(at(0.25 * 2, -0.3 * 2, WALL)));
  assert.ok(shown(at(-0.25 * 2, 0.3 * 2, WALL)));
  // Swapped x and y (a transposed transform): (−0.3, 0.25) is beside the box, (0.25, −0.3) behind it.
  assert.ok(shown(at(-0.3 * 2, 0.25 * 2, WALL)));
});

test("dots on the surface the phone sees show, with noise and drift within the margin", () => {
  assert.ok(shown(at(0.2, -0.1, BOX.depth))); // on the box's front
  assert.ok(shown(at(0.2, -0.1, BOX.depth + 0.15))); // 15 cm behind it (margin at 1.5 m: 0.12 + 0.09)
  assert.ok(shown(at(-0.8, 0, WALL + 0.25))); // 25 cm behind the wall (margin at 3 m: 0.30)
  assert.ok(!shown(at(-0.8, 0, WALL + 0.4))); // the next room through the wall: hidden
  assert.ok(!shown(at(0.2, -0.1, BOX.depth + 0.3))); // 30 cm behind the box's front: inside or behind it
});

test("at the box's edge, a wall dot within a depth texel of it shows", () => {
  // The box's left edge is at x = -0.1 (at its depth): on the wall, just left of it.
  const ndcX = (-0.1 / BOX.depth) * projection[0] - projection[8];
  const nu = 0.5 + 0.5 * ndcX;
  const texelInView = 1 / 90; // the buffer's 90 rows run along the view's x (a quarter turn)
  assert.ok(shown(seenAt(nu - 0.5 * texelInView, 0.5, WALL)));
  assert.ok(!shown(seenAt(nu + 3 * texelInView, 0.5, WALL))); // well inside: hidden
});

test("no depth, unknown depth, outside the depth map or behind the phone: the dot shows", () => {
  const behind = at(0.2 * 2, -0.1 * 2, WALL);
  assert.ok(shown(behind, null));
  assert.equal(depthTexture(null), null);
  assert.equal(depthTexture({ width: 4, height: 4, data: new ArrayBuffer(3), rawValueToMeters: 0.001, normDepthBufferFromNormView: { matrix: uvTransform() } }), null);
  const throwing = { get data() { throw new Error("outside its frame"); }, width: 1, height: 1, rawValueToMeters: 1, normDepthBufferFromNormView: { matrix: uvTransform() } };
  assert.equal(depthTexture(throwing), null);
  // Holes in the depth where the box is: unknown there, so the wall behind it shows.
  const holes = depthTexture(fakeDepth({ projection, holes: (nu, nv) => sceneDepth(nu, nv, projection) === BOX.depth }));
  assert.ok(shown(behind, holes));
  // A depth map covering only the middle 50% of the view: a dot near the view's edge is outside.
  const partial = depthTexture(fakeDepth({ projection, cover: 0.5 }));
  const nearEdge = seenAt(0.05, 0.5, WALL + 2); // 2 m behind the wall, but no depth there
  assert.ok(shown(nearEdge, partial));
  assert.ok(!shown(seenAt(0.5, 0.5, WALL + 2), partial)); // the middle is covered: hidden
  assert.ok(shown(at(0, 0, -1))); // behind the phone
});

test("faded instead of hidden", () => {
  const o = { margin: 0.12, marginShare: 0.06, occludedAlpha: 0.15 };
  assert.equal(dotVisibility(at(0.4, -0.2, WALL), view, projection, tex, o), 0.15);
  assert.equal(dotVisibility(at(-0.8, 0, WALL), view, projection, tex, o), 1);
});
