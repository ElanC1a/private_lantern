import RoomNote from "./RoomNote";
import { metreLines, NOTE_SLOTS, NOTES, ROOM, roomPlanes } from "./roomModel";
import "./Room3D.css";

// The New scan page's room in CSS 3D (ScanRoom.jsx says where it is drawn): the room of
// roomModel.js as flat surfaces (floor, two walls, every face of the furniture) placed with 3D
// transforms in one `transform-style: preserve-3d` scene, each surface an SVG of its points. The
// scene turns slowly back and forth, and the points keep being scanned in the chosen way's manner
// (Room3D.css); all of it is CSS keyframes, nothing runs in JavaScript.
//
//   upload  a curtain crosses the room (the server processing the video) and grey points develop
//           behind it, stay, fade, and again
//   live    the points come in from the left, green, and turn blue a moment later, over and over
//   xr      amber first (the phone sees it), then green (sent), then blue (confirmed); a metre
//           grid on the floor and the room's size
//
// Points are discs on their surface, as in the 3D viewer (components/viewer/PointCloud.jsx).
//
// The notes (what the dots mean, RoomNote.jsx) are a second scene over the first, turning with it
// and each note turning back as much, so it stays upright and faces the viewer while its point
// moves round with the room. A scene of their own: inside the room's, the walls would cut through
// them. Every slot stays mounted (only its note changes with the way), so its turning keeps step
// with the room's.

const BUCKETS = 8;
const { w: W, d: D, h: H } = ROOM;
const YC = 0.45; // the height (m) the scene turns about

// What a group of points shows in each way; null: not shown (the same as the SVG room's).
function stateOf(mode, tier, bucket) {
  if (mode === "upload") return tier === 0 ? "grey" : null;
  if (mode === "live") return tier <= 1 ? (bucket >= BUCKETS - 2 ? "sent" : "confirmed") : null;
  if (mode === "xr") return bucket === BUCKETS - 1 ? "seen" : bucket >= BUCKETS - 3 ? "sent" : "confirmed";
  return null;
}
const ORDER = { grey: 0, seen: 0, sent: 1, confirmed: 2 };

// Per way, each surface's visible points grouped by bucket (state follows the bucket; a way's
// tiers only decide which points it shows): few groups, so few animations to run.
function build(mode) {
  return roomPlanes().map((plane) => {
    const groups = new Map();
    for (const { uv, tier, along } of plane.points) {
      const bucket = Math.min(BUCKETS - 1, Math.floor(along * BUCKETS));
      const state = stateOf(mode, tier, bucket);
      if (!state) continue;
      if (!groups.has(bucket)) groups.set(bucket, { bucket, state, d: "" });
      groups.get(bucket).d += `M${uv[0].toFixed(3)} ${uv[1].toFixed(3)}h0`;
    }
    const orient = plane.u === "x" && plane.v === "z" ? "flat" : plane.u === "x" ? "front" : "side";
    return { ...plane, orient, groups: [...groups.values()].sort((a, b) => ORDER[a.state] - ORDER[b.state]) };
  });
}

const built = {};

const M = (n) => n.toFixed(3);
const line = ([a, b]) => `M${M(a[0])} ${M(a[1])}L${M(b[0])} ${M(b[1])}`;

// `paused`: the room stands still where it is and shows all its points (Room3D.css).
export default function Room3D({ mode, paused = false }) {
  const planes = (built[mode ?? "none"] ??= build(mode));
  const metres = mode === "xr" ? metreLines() : null;
  return (
    <div className="room3d" data-mode={mode ?? "none"} data-paused={paused || undefined}>
      <div className="room3d-scene">
        {planes.map((plane) => (
          <div
            key={plane.id}
            className="room3d-plane"
            data-orient={plane.orient}
            data-kind={plane.box ? "box" : plane.pole ? "pole" : plane.id}
            style={{
              "--x": M(plane.o[0] - W / 2),
              "--y": M(YC - plane.o[1]),
              "--z": M(plane.o[2] - D / 2),
              "--w": M(plane.size[0]),
              "--h": M(plane.size[1]),
            }}
          >
            <svg viewBox={`0 0 ${M(plane.size[0])} ${M(plane.size[1])}`} preserveAspectRatio="none" focusable="false">
              {plane.id === "floor" && metres && (
                <g className="room3d-metric">
                  {metres.grid.map(([a, b], n) => (
                    <path key={n} className="room3d-grid" d={line([[a[0], a[2]], [b[0], b[2]]])} />
                  ))}
                  <path className="room3d-dim" d={metres.dims.slice(0, 3).map(([a, b]) => line([[a[0], a[2]], [b[0], b[2]]])).join("")} />
                  {/* text drawn at 100× and scaled down: a 0.3px font is drawn blurred */}
                  <text className="room3d-size" transform={`translate(${metres.labels[0].at[0]} ${metres.labels[0].at[2]}) scale(0.01)`}>
                    {metres.labels[0].text}
                  </text>
                </g>
              )}
              {plane.id === "wall-z" && metres && (
                <g className="room3d-metric">
                  <path className="room3d-dim" d={metres.dims.slice(3).map(([a, b]) => line([[a[0], H - a[1]], [b[0], H - b[1]]])).join("")} />
                  <text className="room3d-size" transform={`translate(${metres.labels[1].at[0] + 0.1} ${H - metres.labels[1].at[1]}) scale(0.01)`} textAnchor="start">
                    {metres.labels[1].text}
                  </text>
                </g>
              )}
              {/* keyed: another way starts its scanning from the beginning */}
              <g key={mode ?? "none"}>
                {plane.groups.map((g) => (
                    <g key={g.bucket} className="room3d-dots" data-s={g.state} style={{ "--b": g.bucket }}>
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
          </div>
        ))}
        {mode === "upload" && <div className="room3d-sweep" />}
      </div>
      <div className="room3d-notes">
        {Object.entries(NOTE_SLOTS).map(([slot, { at, side, narrow }]) => {
          const note = NOTES[mode]?.find((n) => n.slot === slot);
          return (
            <div key={slot} className="room3d-note" style={{ "--x": M(at[0] - W / 2), "--y": M(YC - at[1]), "--z": M(at[2] - D / 2) }}>
              {/* keyed: a new note comes in anew */}
              {note && <RoomNote key={mode} note={note} side={side} narrow={narrow} />}
            </div>
          );
        })}
      </div>
    </div>
  );
}
