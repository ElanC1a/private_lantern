import { range } from "../room/pointRoom";

// The room behind the New scan page, in metres, shared by its two drawings: the flat SVG seen from
// the front corner (ScanRoom.jsx) and the turning CSS 3D one (Room3D.jsx). Seen from the front
// corner, x runs to the front right, z to the front left, y up; the walls stand at x = 0 and
// z = 0, at the back. The furniture follows the sketch the page was designed from: a cabinet on
// the left, a chair at the back, a sofa in the middle, a lamp on the right, a low table.
//
// Every point has a tier (which ways show it: Upload tier 0, Live 0–1, AR all) and `along`, 0 at
// the left of the picture and 1 at the right: the way a camera passes along the walls, which the
// arrival and the continuous scanning both follow.

export const ROOM = { w: 5.2, d: 4.0, h: 2.4 };
const TIER_LIMITS = [0.17, 0.45];

// [x0, x1, y0, y1, z0, z1]
export const BOXES = {
  cabinet: [0.05, 0.5, 0, 1.1, 2.3, 3.5],
  sofa: [1.9, 3.7, 0, 0.42, 1.5, 2.4],
  sofaBack: [1.9, 3.7, 0.42, 0.85, 1.5, 1.72],
  table: [2.3, 3.2, 0.36, 0.42, 2.85, 3.4],
  chairSeat: [1.25, 1.7, 0.42, 0.47, 0.55, 1.0],
  chairBack: [1.25, 1.7, 0.47, 0.95, 0.55, 0.6],
  shade: [4.6, 4.92, 1.45, 1.7, 0.32, 0.64],
};
export const POLES = [
  // [x, z, y0, y1]: legs and the lamp's pole
  [1.27, 0.57, 0, 0.42], [1.68, 0.57, 0, 0.42], [1.27, 0.98, 0, 0.42], [1.68, 0.98, 0, 0.42],
  [2.33, 2.88, 0, 0.36], [3.17, 2.88, 0, 0.36], [2.33, 3.37, 0, 0.36], [3.17, 3.37, 0, 0.36],
  [4.76, 0.48, 0, 1.45],
];

// A box's visible surfaces as points: its top and the two faces towards the viewer (+x, +z).
function boxPoints([x0, x1, y0, y1, z0, z1], step = 0.1) {
  const pts = [];
  for (const x of range(x0, x1, step)) for (const z of range(z0, z1, step)) pts.push([x, y1, z]);
  if (y1 - y0 > 0.1) {
    for (const z of range(z0, z1, step)) for (const y of range(y0 + 0.04, y1 - 0.04, step)) pts.push([x1, y, z]);
    for (const x of range(x0, x1, step)) for (const y of range(y0 + 0.04, y1 - 0.04, step)) pts.push([x, y, z1]);
  }
  return pts;
}

function surfacePoints() {
  const { w, d, h } = ROOM;
  const pts = [];
  for (const x of range(0.2, w - 0.1, 0.3)) for (const z of range(0.2, d - 0.1, 0.3)) pts.push([x, 0, z]);
  for (const y of range(0.18, h, 0.3)) {
    for (const x of range(0.2, w, 0.3)) pts.push([x, y, 0]);
    for (const z of range(0.2, d, 0.3)) pts.push([0, y, z]);
  }
  for (const x of range(0.1, w, 0.14)) pts.push([x, 0, 0]);
  for (const z of range(0.1, d, 0.14)) pts.push([0, 0, z]);
  for (const y of range(0.1, h, 0.14)) pts.push([0, y, 0]);
  for (const box of Object.values(BOXES)) pts.push(...boxPoints(box));
  for (const [x, z, y0, y1] of POLES) for (const y of range(y0 + 0.05, y1, 0.08)) pts.push([x, y, z]);
  return pts;
}

// A fixed sequence in [0, 1): the same scatter and tiers on every visit.
function sequence(seed) {
  let s = seed;
  return () => {
    s = (s * 48271) % 2147483647;
    return s / 2147483647;
  };
}

// [{ p: [x, y, z], tier, along, seed }], with a small scanned-looking scatter.
export function roomPoints({ lite = false } = {}) {
  const { w, d } = ROOM;
  const rank = sequence(7);
  const keep = sequence(99);
  const jitter = sequence(1234);
  const out = [];
  for (const [x, y, z] of surfacePoints()) {
    const r = rank();
    const kept = keep() < 0.5;
    const jx = (jitter() - 0.5) * 0.03;
    const jy = (jitter() - 0.5) * 0.03;
    const jz = (jitter() - 0.5) * 0.03;
    if (lite && !kept) continue; // lite mode: half the points
    out.push({
      p: [x + jx, y + jy, z + jz],
      tier: r < TIER_LIMITS[0] ? 0 : r < TIER_LIMITS[1] ? 1 : 2,
      along: Math.min(0.999, Math.max(0, (x - z + d) / (w + d))),
      seed: r,
    });
  }
  return out;
}

// The outlines the sketch draws: the floor's edges, the corners as upright lines, the back walls'
// tops, and every piece of furniture's edges. [[a, b], …] in metres.
export function roomLines() {
  const { w, d, h } = ROOM;
  const lines = [
    [[0, 0, 0], [w, 0, 0]], [[w, 0, 0], [w, 0, d]], [[w, 0, d], [0, 0, d]], [[0, 0, d], [0, 0, 0]],
    [[0, 0, 0], [0, h, 0]], [[w, 0, 0], [w, h, 0]], [[0, 0, d], [0, h, d]], [[w, 0, d], [w, h * 0.35, d]],
    [[0, h, 0], [w, h, 0]], [[0, h, 0], [0, h, d]],
  ];
  for (const [x0, x1, y0, y1, z0, z1] of Object.values(BOXES)) {
    const c = (x, y, z) => [x, y, z];
    const ring = (y) => [[c(x0, y, z0), c(x1, y, z0)], [c(x1, y, z0), c(x1, y, z1)], [c(x1, y, z1), c(x0, y, z1)], [c(x0, y, z1), c(x0, y, z0)]];
    lines.push(...ring(y0), ...ring(y1));
    for (const [x, z] of [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]) lines.push([c(x, y0, z), c(x, y1, z)]);
  }
  for (const [x, z, y0, y1] of POLES) lines.push([[x, y0, z], [x, y1, z]]);
  return lines;
}

// AR: a one-metre grid on the floor and the room's measured width and height.
export function metreLines() {
  const { w, d, h } = ROOM;
  const grid = [...range(1, w - 0.01, 1).map((x) => [[x, 0, 0], [x, 0, d]]), ...range(1, d - 0.01, 1).map((z) => [[0, 0, z], [w, 0, z]])];
  const off = 0.45;
  const tick = 0.12;
  const width = [
    [[0, 0, d + off], [w, 0, d + off]],
    [[0, 0, d + off - tick], [0, 0, d + off + tick]],
    [[w, 0, d + off - tick], [w, 0, d + off + tick]],
  ];
  const height = [
    [[w + off, 0, 0], [w + off, h, 0]],
    [[w + off - tick, 0, 0], [w + off + tick, 0, 0]],
    [[w + off - tick, h, 0], [w + off + tick, h, 0]],
  ];
  return {
    grid,
    dims: [...width, ...height],
    labels: [
      { at: [w / 2, 0, d + off + 0.4], text: `${w.toFixed(1)} m` },
      { at: [w + off + 0.4, h / 2, 0], text: `${h.toFixed(1)} m` },
    ],
  };
}

// ---------- the room as flat surfaces, for the CSS 3D drawing ----------
// Each surface ("plane") is a rectangle in the room: its corner `o`, its two directions ("x", "z":
// along that axis; "down": downwards), its size in metres, and the points that lie on it, in its
// own coordinates (u along the first direction, v along the second). Every point of roomPoints()
// lands on exactly one plane: furniture first, then the poles, then the walls and the floor.
export function roomPlanes({ lite = false } = {}) {
  const { w, d, h } = ROOM;
  const planes = [
    { id: "floor", o: [0, 0, 0], u: "x", v: "z", size: [w, d] },
    { id: "wall-z", o: [0, h, 0], u: "x", v: "down", size: [w, h] },
    { id: "wall-x", o: [0, h, 0], u: "z", v: "down", size: [d, h] },
  ];
  const furniture = [];
  for (const [name, [x0, x1, y0, y1, z0, z1]] of Object.entries(BOXES)) {
    furniture.push({ id: `${name}-top`, o: [x0, y1, z0], u: "x", v: "z", size: [x1 - x0, z1 - z0], box: true });
    if (y1 - y0 > 0.1) {
      furniture.push({ id: `${name}-x`, o: [x1, y1, z0], u: "z", v: "down", size: [z1 - z0, y1 - y0], box: true });
      furniture.push({ id: `${name}-z`, o: [x0, y1, z1], u: "x", v: "down", size: [x1 - x0, y1 - y0], box: true });
    }
  }
  const poles = POLES.map(([x, z, y0, y1], n) => ({ id: `pole-${n}`, o: [x - 0.02, y1, z], u: "x", v: "down", size: [0.04, y1 - y0], pole: true }));
  const all = [...furniture, ...poles, ...planes];
  for (const plane of all) plane.points = [];

  const near = (a, b) => Math.abs(a - b) < 0.035;
  const within = (a, lo, hi) => a > lo - 0.035 && a < hi + 0.035;
  // the point in the plane's own coordinates, or null if it is not on it
  function onPlane(plane, [x, y, z]) {
    const [ox, oy, oz] = plane.o;
    const [sw, sh] = plane.size;
    let u;
    let v;
    if (plane.u === "x" && plane.v === "z") {
      if (!near(y, oy)) return null;
      [u, v] = [x - ox, z - oz];
    } else if (plane.u === "x" && plane.v === "down") {
      if (!near(z, oz)) return null;
      [u, v] = [x - ox, oy - y];
    } else {
      if (!near(x, ox)) return null;
      [u, v] = [z - oz, oy - y];
    }
    return within(u, 0, sw) && within(v, 0, sh) ? [u, v] : null;
  }
  for (const point of roomPoints({ lite })) {
    for (const plane of all) {
      const at = onPlane(plane, point.p);
      if (at) {
        plane.points.push({ ...point, uv: at });
        break;
      }
    }
  }
  return all;
}

// ---------- notes drawn in the room ----------
// What the dots mean, as notes on the drawing (a technical drawing's callouts): a sample dot on
// the room, a leader line, a short label. Each note stands at a slot, a fixed point in the room
// (metres), on a surface where the chosen way shows that kind of dot (`along` decides a point's
// state: ScanRoom.jsx and Room3D.jsx). The slots stay put across the ways, so in the turning
// room a note is never rebuilt, only its words and dot change. `side`: where its label goes on a
// wide screen ("left" or "right", up from the dot; "-down": below it); `narrow`: on a portrait
// screen, where the room stands in the headline's narrow column and the labels must stay inside
// it (not run under the block of words) and clear of each other.
//   kind   grey (Upload's model), seen (amber), sent (green), confirmed (blue), metre (the grid)
//   short  the label on the drawing; long: the words of the tutorials (components/help/), for
//          screen readers (the drawing is hidden from them). Both are keys of
//          i18n/areas/newscan.js, put into words where they are shown
export const NOTE_SLOTS = {
  a: { at: [4.3, 1.95, 0], side: "right", narrow: "left-down" }, // back wall, right: the newest points (the camera ends there)
  b: { at: [2.6, 1.3, 0], side: "right", narrow: "left" }, // back wall, middle
  c: { at: [0.5, 0.6, 2.9], side: "left", narrow: "right" }, // the cabinet's front: the oldest, confirmed points
  d: { at: [4, 0, 3], side: "right", narrow: "left" }, // the floor's metre grid
};

export const NOTES = {
  upload: [{ slot: "b", kind: "grey", short: "newscan.note.uploadGrey.short", long: "newscan.note.uploadGrey.long" }],
  live: [
    { slot: "a", kind: "sent", short: "newscan.note.liveSent.short", long: "newscan.note.liveSent.long" },
    { slot: "c", kind: "confirmed", short: "newscan.note.liveConfirmed.short", long: "newscan.note.liveConfirmed.long" },
  ],
  xr: [
    { slot: "a", kind: "seen", short: "newscan.note.xrSeen.short", long: "newscan.note.xrSeen.long" },
    { slot: "b", kind: "sent", short: "newscan.note.xrSent.short", long: "newscan.note.xrSent.long" },
    { slot: "c", kind: "confirmed", short: "newscan.note.xrConfirmed.short", long: "newscan.note.xrConfirmed.long" },
    { slot: "d", kind: "metre", short: "newscan.note.xrMetre.short", long: "newscan.note.xrMetre.long" },
  ],
};
