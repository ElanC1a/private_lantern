import { useState } from "react";
import { useT } from "../../i18n";
import { cloud, project } from "../room/pointRoom";
import { DOT_STYLES } from "../scan/dotStyles";
import { liteMode } from "../../utils/motion";
import Room3D from "./Room3D";
import { useHeavyRoom } from "./roomMotion";
import RoomNote from "./RoomNote";
import { metreLines, NOTE_SLOTS, NOTES, ROOM, roomLines, roomPoints } from "./roomModel";
import "./ScanRoom.css";

// The New scan page's background (pages/Scan.jsx): the room of roomModel.js as scanned points,
// showing what the chosen way of scanning really shows (decorative: aria-hidden, no focus, no
// pointer), with notes that say what its dots mean (RoomNote.jsx). Two drawings:
//
//   - CSS 3D (Room3D.jsx): the room slowly turns and keeps scanning, in the chosen way's own
//     manner, all of it CSS animations. Only on a computer (a mouse: hover and a fine pointer),
//     outside lite mode and without "reduce motion". It moves for as long as the page is open, so
//     the page offers to pause it (RoomPause below, WCAG 2.2.2): then it stands still where it
//     is, every point shown, and stays so on the next visit (remembered in this browser).
//   - SVG (everywhere else): the same room seen from the front corner, its points arriving once
//     (CSS, ScanRoom.css): still in lite mode and with less motion.
//
//   upload  few points, grey, and only after a "processing" line: nothing shows while you film
//   live    more points, green (new) turning blue with a white ring (the server's rough model)
//   xr      all points: amber (the phone saw it, not sent), green (sent), blue (confirmed), and
//           a metre grid with the room's size: AR models are in metres
// Colours, sizes and rings come from components/scan/dotStyles.js, as in the tutorials.

const BUCKETS = 8;

// What a group of points shows in each way (see above); null: not shown.
function stateOf(mode, tier, bucket) {
  if (mode === "upload") return tier === 0 ? "grey" : null;
  if (mode === "live") return tier <= 1 ? (bucket >= BUCKETS - 2 ? "sent" : "confirmed") : null;
  if (mode === "xr") return bucket === BUCKETS - 1 ? "seen" : bucket >= BUCKETS - 3 ? "sent" : "confirmed";
  return null;
}
const ORDER = { grey: 0, seen: 0, sent: 1, confirmed: 2 }; // blue is drawn on top, as over the camera

const rgba = ({ rgb }, a) => `rgba(${rgb.map((v) => Math.round(v * 255)).join(", ")}, ${a})`;
const COLOURS = {
  "--dot-seen": rgba(DOT_STYLES[0], 0.6), // faint, as over the camera (a little stronger: it is small here)
  "--dot-sent": rgba(DOT_STYLES[1], 1),
  "--dot-confirmed": rgba(DOT_STYLES[2], 1),
};

// ---------- the SVG drawing ----------

function buildSvg(lite) {
  const groups = new Map();
  for (const { p, tier, along } of roomPoints({ lite })) {
    const bucket = Math.min(BUCKETS - 1, Math.floor(along * BUCKETS));
    const key = tier * BUCKETS + bucket;
    if (!groups.has(key)) groups.set(key, { tier, bucket, points: [] });
    groups.get(key).points.push(p);
  }
  const path = (lines) => lines.map(([a, b]) => `M${project(a).map((v) => v.toFixed(1)).join(" ")}L${project(b).map((v) => v.toFixed(1)).join(" ")}`).join("");
  const metres = metreLines();
  const { w, d, h } = ROOM;
  const corners = [[0, h, 0], [w + 1.3, h, 0], [0, 0, d + 1.3], [w, 0, d + 1], [w + 1.2, 0, 0], [0, h, d]].map(project);
  const pad = 8;
  const minX = Math.min(...corners.map((c) => c[0])) - pad;
  const maxX = Math.max(...corners.map((c) => c[0])) + pad;
  const minY = Math.min(...corners.map((c) => c[1])) - pad;
  const maxY = Math.max(...corners.map((c) => c[1])) + pad;
  // where each note's slot is, in % of the drawing (its box has the viewBox's proportions)
  const slots = Object.fromEntries(
    Object.entries(NOTE_SLOTS).map(([key, { at }]) => {
      const [x, y] = project(at);
      return [key, { left: `${(((x - minX) / (maxX - minX)) * 100).toFixed(2)}%`, top: `${(((y - minY) / (maxY - minY)) * 100).toFixed(2)}%` }];
    })
  );
  return {
    ratio: ((maxX - minX) / (maxY - minY)).toFixed(4),
    slots,
    viewBox: [minX, minY, maxX - minX, maxY - minY].map((v) => v.toFixed(1)).join(" "),
    sweep: { x: minX, y1: minY, y2: maxY, distance: maxX - minX },
    outline: roomLines().map((line) => path([line])),
    grid: metres.grid.map((line) => path([line])),
    dims: path(metres.dims),
    labels: metres.labels.map(({ at, text }) => ({ at: project(at), text })),
    groups: [...groups.values()].map((g) => ({ ...g, d: cloud(g.points, 11 + g.tier * BUCKETS + g.bucket) })),
  };
}

const built = {};
const svgFor = (lite) => (built[lite] ??= buildSvg(lite));

function SvgRoom({ mode }) {
  const [lite] = useState(liteMode);
  const room = svgFor(lite);
  const shown = room.groups
    .map((g) => ({ ...g, state: stateOf(mode, g.tier, g.bucket) }))
    .filter((g) => g.state)
    .sort((a, b) => ORDER[a.state] - ORDER[b.state]);
  return (
    // a box with the drawing's proportions (ScanRoom.css), so the notes can stand at percentages
    <div className="scan-room-flat" style={{ "--ratio": room.ratio }}>
      <svg className="scan-room-svg" viewBox={room.viewBox} preserveAspectRatio="xMidYMid meet" focusable="false">
        <g className="scan-room-outline">
          {room.outline.map((d, n) => (
            <path key={n} d={d} pathLength="1" style={{ "--n": n % 10 }} />
          ))}
        </g>
        {/* keyed: another way is a new drawing, so its arrival plays */}
        <g key={mode ?? "none"} className="scan-room-mode">
          {mode === "xr" && (
            <g className="scan-room-metric">
              {room.grid.map((d, n) => (
                <path key={n} className="scan-room-grid" d={d} pathLength="1" />
              ))}
              <path className="scan-room-dim" d={room.dims} />
              <text className="scan-room-size" x={room.labels[0].at[0]} y={room.labels[0].at[1]} transform={`rotate(30 ${room.labels[0].at.join(" ")})`}>
                {room.labels[0].text}
              </text>
              <text className="scan-room-size" x={room.labels[1].at[0]} y={room.labels[1].at[1]} textAnchor="start">
                {room.labels[1].text}
              </text>
            </g>
          )}
          {mode === "upload" && <line className="scan-room-sweep" x1={room.sweep.x} x2={room.sweep.x} y1={room.sweep.y1} y2={room.sweep.y2} style={{ "--distance": `${room.sweep.distance}px` }} />}
          {shown.map((g) => (
            <g key={`${g.tier}-${g.bucket}`} className="scan-room-dots" data-s={g.state} style={{ "--b": g.bucket }}>
              {(g.state === "sent" || g.state === "confirmed") && (
                <>
                  <path className="rim" d={g.d} />
                  <path className="ring" d={g.d} />
                </>
              )}
              <path className="core" d={g.d} />
            </g>
          ))}
        </g>
      </svg>
      {(NOTES[mode] ?? []).map((note) => (
        <span key={`${mode}-${note.slot}`} className="scan-room-note-at" style={room.slots[note.slot]}>
          <RoomNote note={note} side={NOTE_SLOTS[note.slot].side} narrow={NOTE_SLOTS[note.slot].narrow} />
        </span>
      ))}
    </div>
  );
}

// ---------- which drawing ----------
// (useHeavyRoom, roomMotion.js: a computer with a mouse, full motion, not lite)

// `paused`: the turning room stands still (usePausedRoom, RoomPause).
export default function ScanRoom({ mode, paused = false }) {
  const heavy = useHeavyRoom();
  return (
    <div className="scan-room" data-mode={mode ?? "none"} aria-hidden="true" style={COLOURS}>
      {/* where the room stands (Scan.css), a size container both drawings scale to */}
      <div className="scan-room-focus">{heavy ? <Room3D mode={mode} paused={paused} /> : <SvgRoom mode={mode} />}</div>
    </div>
  );
}

// ---------- pausing the turning room ----------
// (whether it is paused: usePausedRoom, roomMotion.js)

// A small toggle, set as the page's small print: a round icon and its word, both saying what a
// press does next: "Pause animation" (two bars) while the room turns, "Play animation" (a
// triangle) while it stands still. Its name is its word, so it changes with it and there is no
// aria-pressed (WAI-ARIA APG: a toggle either keeps its name and is pressed, or changes its name;
// never both). The button stays the same element, so the focus stays on it; after a press a
// polite status says what happened.
export function RoomPause({ paused, onChange }) {
  const t = useT();
  const [said, setSaid] = useState(false);
  return (
    <>
      <button
        type="button"
        className="room-pause"
        data-paused={paused || undefined}
        onClick={() => {
          onChange(!paused);
          setSaid(true);
        }}
      >
        <span className="room-pause-icon" aria-hidden="true">
          <svg viewBox="0 0 10 10" width="10" height="10" focusable="false">
            <path className="room-pause-bars" d="M3 1.5v7M7 1.5v7" />
            <path className="room-pause-play" d="M3.2 1.7L8.6 5L3.2 8.3Z" />
          </svg>
        </span>
        <span className="room-pause-label">{t(paused ? "newscan.play" : "newscan.pause")}</span>
      </button>
      <span className="sr-only" role="status" aria-live="polite">
        {said ? t(paused ? "newscan.paused" : "newscan.playing") : ""}
      </span>
    </>
  );
}
