import { box, chair, cloud, project, range, shelfLeft, table } from "./pointRoom";
import "./StateRoom.css";

// Small drawings of a scan that is not (or not yet) a room: the same room of points as the 404
// page (pages/NotFound.jsx), drawn by components/room/pointRoom.js, in five states.
//
//   processing   the room assembling: what is built so far is solid, the part being built half
//                there, the rest a faint ghost. `progress` (0–1) says how far it is.
//   failed       the room falling apart: one half stands, the other is a heap of scattered points.
//   incomplete   the room with a gap, outlined: footage is missing there.
//   misaligned   two fragments of the room (the two scans) that do not line up.
//   empty        the bare walls and floor, nothing in them: there is nothing to show.
//
// Only a picture (aria-hidden): the page says in words what it shows. Every animation is CSS
// (StateRoom.css), plays once and is off under reduced motion and in lite mode.
const SIZE = { w: 3.2, d: 2.4, h: 1.2 };

// The room's parts, each a list of points in metres (x right-back, z left-back, y up).
function parts() {
  const floor = [];
  for (const x of range(0.2, SIZE.w, 0.4)) for (const z of range(0.2, SIZE.d, 0.4)) floor.push([x, 0, z]);
  const back = [];
  const left = [];
  for (const y of range(0.1, SIZE.h, 0.2)) {
    for (const x of range(0, SIZE.w, 0.2)) back.push([x, y, 0]);
    for (const z of range(0.2, SIZE.d, 0.2)) left.push([0, y, z]);
  }
  // denser edges where the walls meet the floor and each other, so the corner reads
  for (const x of range(0.07, SIZE.w, 0.07)) back.push([x, 0, 0]);
  for (const z of range(0.07, SIZE.d, 0.07)) left.push([0, 0, z]);
  for (const y of range(0.07, SIZE.h, 0.07)) left.push([0, y, 0]);
  return {
    floor,
    back,
    left,
    desk: table(1.3, 2.5, 0.1, 0.7, 0.75),
    chair: chair(1.7, 2.1, 0.95, 1.35),
    crate: box(2.55, 2.95, 1.55, 1.95, 0.4),
    shelf: shelfLeft(0.35, 0.9, 2.0, 1.1),
  };
}

// A fixed random number generator (the same drawing on every visit), values in [0, 1).
function random(seed) {
  let s = seed;
  return () => (s = (s * 16807) % 2147483647) / 2147483647;
}

// The drawing's frame: the room's corners, with a margin for scattered or shifted points.
const corners = [[0, SIZE.h, 0], [SIZE.w, 0, 0], [0, 0, SIZE.d], [SIZE.w, 0, SIZE.d], [SIZE.w + 0.5, 0, SIZE.d + 0.3]].map(project);
const PAD = 14;
const minX = Math.min(...corners.map((c) => c[0])) - PAD;
const maxX = Math.max(...corners.map((c) => c[0])) + PAD;
const minY = Math.min(...corners.map((c) => c[1])) - PAD;
const maxY = Math.max(...corners.map((c) => c[1])) + PAD;
const VIEW_BOX = `${minX.toFixed(1)} ${minY.toFixed(1)} ${(maxX - minX).toFixed(1)} ${(maxY - minY).toFixed(1)}`;
const ASPECT = `${(maxX - minX).toFixed(1)} / ${(maxY - minY).toFixed(1)}`;

const polygon = (points) => points.map((p) => project(p).map((v) => v.toFixed(1)).join(",")).join(" ");

// The order the room is built in while processing: floor, walls, then the furniture.
function processingDrawing() {
  const p = parts();
  const layers = [p.floor, p.back, p.left, p.desk, [...p.chair, ...p.crate], p.shelf];
  // each layer in two halves, so the one being built can show half of its points
  return layers.map((points, n) => ({ a: cloud(points.filter((_, i) => i % 2 === 0), 50 + n), b: cloud(points.filter((_, i) => i % 2 === 1), 70 + n) }));
}

function failedDrawing() {
  const p = parts();
  const standing = [...p.floor.filter(([x]) => x < 1.5), ...p.left, ...p.shelf, ...p.back.filter(([x]) => x < 1.3)];
  const rubble = [...p.floor.filter(([x]) => x >= 1.5), ...p.back.filter(([x]) => x >= 1.3), ...p.desk, ...p.chair, ...p.crate];
  const r = random(11);
  // Half of the rest is lost; the other half has slumped and drifted: a heap, not a room.
  const heap = rubble.filter(() => r() < 0.5).map(([x, y, z]) => [x + (r() - 0.5) * 0.45, y * (0.15 + 0.5 * r()), z + (r() - 0.3) * 0.5]);
  return { standing: cloud(standing, 21), heap: cloud(heap, 22) };
}

// The gap: the right of the back wall, with the end of the desk and the floor in front of it.
const GAP = { x0: 1.9, z1: 1.1 };
function incompleteDrawing() {
  const p = parts();
  const inGap = ([x, y, z]) => x > GAP.x0 && z < GAP.z1 && !(y === 0 && z === 0 && x < GAP.x0 + 0.1);
  const all = [...p.floor, ...p.back, ...p.left, ...p.desk, ...p.chair, ...p.crate, ...p.shelf];
  return {
    room: cloud(all.filter((pt) => !inGap(pt)), 31),
    wall: polygon([[GAP.x0, 0, 0], [SIZE.w, 0, 0], [SIZE.w, SIZE.h, 0], [GAP.x0, SIZE.h, 0]]),
    floor: polygon([[GAP.x0, 0, 0], [SIZE.w, 0, 0], [SIZE.w, 0, GAP.z1], [GAP.x0, 0, GAP.z1]]),
  };
}

// Two fragments: the left of the room (the earlier scan) and the right, turned and shifted (the
// newer scan), so the floor and the corner do not meet.
function misalignedDrawing() {
  const p = parts();
  const first = [...p.left, ...p.shelf, ...p.chair, ...p.floor.filter(([x]) => x < 1.6), ...p.back.filter(([x]) => x < 0.9)];
  const second = [...p.back.filter(([x]) => x >= 0.5), ...p.desk, ...p.crate, ...p.floor.filter(([x]) => x >= 1.2)];
  const turn = (18 * Math.PI) / 180;
  const [cx, cz] = [1.6, 0.6];
  const moved = second.map(([x, y, z]) => {
    const dx = x - cx;
    const dz = z - cz;
    return [cx + dx * Math.cos(turn) - dz * Math.sin(turn) + 0.35, y + 0.12, cz + dx * Math.sin(turn) + dz * Math.cos(turn) + 0.4];
  });
  return { first: cloud(first, 41), second: cloud(moved, 42) };
}

function emptyDrawing() {
  const p = parts();
  return { floor: cloud(p.floor, 61), walls: cloud([...p.back, ...p.left], 62) };
}

const BUILDERS = { processing: processingDrawing, failed: failedDrawing, incomplete: incompleteDrawing, misaligned: misalignedDrawing, empty: emptyDrawing };
const drawings = {}; // each built once, the first time it is drawn
const drawing = (kind) => (drawings[kind] ??= BUILDERS[kind]());

export default function StateRoom({ kind, progress = 0, className = "" }) {
  const d = drawing(BUILDERS[kind] ? kind : "empty");
  return (
    <div className={`state-room state-room-${kind} ${className}`} style={{ "--state-aspect": ASPECT }} aria-hidden="true">
      <svg className="state-room-svg" viewBox={VIEW_BOX} focusable="false">
        {kind === "processing" && <Assembling layers={d} progress={progress} />}
        {kind === "failed" && (
          <>
            <path className="st-dots st-solid" d={d.standing} />
            <path className="st-dots st-heap" d={d.heap} />
          </>
        )}
        {kind === "incomplete" && (
          <>
            <path className="st-dots st-solid" d={d.room} />
            <polygon className="st-gap" points={d.wall} />
            <polygon className="st-gap" points={d.floor} />
          </>
        )}
        {kind === "misaligned" && (
          <>
            <path className="st-dots st-solid" d={d.first} />
            <g className="st-second">
              <path className="st-dots st-other" d={d.second} />
            </g>
          </>
        )}
        {(kind === "empty" || !BUILDERS[kind]) && (
          <>
            <path className="st-dots st-faint" d={d.floor} />
            <path className="st-dots st-bare" d={d.walls} />
          </>
        )}
      </svg>
      {kind === "empty" && <span className="st-sweep" />}
    </div>
  );
}

// The room so far: `progress` of its layers built, the next one half there, the rest a ghost.
function Assembling({ layers, progress }) {
  const built = Math.min(layers.length, Math.floor(Math.max(0, progress) * layers.length)); // at 0 the floor is being built
  return layers.map((layer, n) => {
    const state = n < built ? "built" : n === built ? "forming" : "ghost";
    return (
      <g key={n} className={`st-layer st-${state}`} style={{ "--n": n }}>
        <path className="st-dots st-half-a" d={layer.a} />
        <path className="st-dots st-half-b" d={layer.b} />
      </g>
    );
  });
}
