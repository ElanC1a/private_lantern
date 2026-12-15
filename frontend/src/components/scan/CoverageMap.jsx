import { useEffect, useRef } from "react";

// The round map in the bottom left of both scanning views: the room from above, turned so that up
// is where the phone looks (like a car's navigation), you in the middle as a white arrow. One
// frame and one visual vocabulary for both modes; what is drawn inside is the mode's own
// (components/xr/Minimap.jsx: cells, walls or sectors from WebXR and depth; components/live/
// LiveMinimap.jsx: the server's model and a ring of compass directions):
//
//   filmed    solid green line    missing   dashed red line, thinner; the one to film next
//                                           dashed and as thick as a filmed one
//   (not by colour alone, WCAG 1.4.1: a missing stretch is dashed and thin, a filmed one solid)
//   path      cyan line           frames    white marks on the path, one per frame kept
//   start     white circle        surfaces  faint white (floor cells, model points)
//
// The tutorials' map swatches (help/parts.jsx) use the same values.

export const MAP_SIZE = 168; // CSS pixels: big enough to read at arm's length (CSS may show it smaller)
export const MAP_COLOURS = {
  filmed: "#2e9e5b",
  missing: "#e5484d",
  path: "rgba(56, 225, 255, 0.8)",
  marker: "#fff", // frames on the path, the start, you
  faint: "rgba(255, 255, 255, 0.25)",
  disc: "rgba(24, 16, 17, 0.62)", // the dark glass of the other controls over the camera
  edge: "rgba(255, 255, 255, 0.22)",
};
export const MAP_LINE = 5; // a filmed stretch: solid
export const MAP_MISSING_LINE = 2.5; // a missing stretch: dashed (MAP_DASH)
export const MAP_TARGET_LINE = 6; // the missing one to film next: dashed, thick
export const MAP_DASH = [4, 3.5]; // dash, gap (butt ends: round ones would close the gaps)
export const MAP_TARGET_DASH = [6, 4];

// `draw(ctx, half)`: the mode's content, in CSS pixels, centred on (half, half), clipped to the
// disc. Called again whenever `draw` changes (a new function per render is fine: the map is
// redrawn a few times a second anyway).
export default function CoverageMap({ label, draw }) {
  const canvas = useRef(null);

  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const ratio = window.devicePixelRatio || 1;
    c.width = MAP_SIZE * ratio;
    c.height = MAP_SIZE * ratio;
    const ctx = c.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const half = MAP_SIZE / 2;
    ctx.clearRect(0, 0, MAP_SIZE, MAP_SIZE);
    ctx.save();
    ctx.beginPath();
    ctx.arc(half, half, half - 1, 0, 2 * Math.PI);
    ctx.fillStyle = MAP_COLOURS.disc;
    ctx.fill();
    ctx.lineWidth = 1;
    ctx.strokeStyle = MAP_COLOURS.edge;
    ctx.stroke();
    ctx.clip();
    draw(ctx, half);
    drawYou(ctx, half);
    ctx.restore();
  }, [draw]);

  return <canvas ref={canvas} className="scan-minimap" role="img" aria-label={label} />;
}

// A stretch of the coverage: solid green filmed; dashed red missing, thin, thick for the one to
// film next. Sets the line's ends too (call it after any lineCap of your own).
export function coverageStroke(ctx, filmed, target) {
  ctx.strokeStyle = filmed ? MAP_COLOURS.filmed : MAP_COLOURS.missing;
  ctx.lineWidth = filmed ? MAP_LINE : target ? MAP_TARGET_LINE : MAP_MISSING_LINE;
  ctx.setLineDash(filmed ? [] : target ? MAP_TARGET_DASH : MAP_DASH);
  if (!filmed) ctx.lineCap = "butt";
}

// A wall cell seen from depth (the AR map): filmed a full square, missing only its outline.
export function coverageCell(ctx, x, y, size, filmed) {
  if (filmed || size < 4) {
    ctx.fillStyle = filmed ? MAP_COLOURS.filmed : MAP_COLOURS.missing;
    const s = filmed ? size : size * 0.5; // too small to outline: a smaller square
    ctx.fillRect(x - s / 2, y - s / 2, s, s);
    return;
  }
  ctx.strokeStyle = MAP_COLOURS.missing;
  ctx.lineWidth = 1;
  ctx.setLineDash([]);
  ctx.strokeRect(x - size / 2 + 0.5, y - size / 2 + 0.5, size - 1, size - 1);
}

// The path walked ([x, y, z] points, top-down through toScreen(x, z)), a white mark per frame kept
// (`frames`, the same kind of points) and a circle where the scan started.
export function drawPath(ctx, toScreen, { path = [], frames = [], start = null }) {
  ctx.setLineDash([]);
  if (path.length >= 2) {
    ctx.beginPath();
    path.forEach((p, i) => {
      const [sx, sy] = toScreen(p[0], p[2]);
      if (i === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    });
    ctx.strokeStyle = MAP_COLOURS.path;
    ctx.lineWidth = 2;
    ctx.lineCap = "round";
    ctx.stroke();
  }
  ctx.fillStyle = MAP_COLOURS.marker;
  for (const p of frames) {
    const [sx, sy] = toScreen(p[0], p[2]);
    ctx.fillRect(sx - 1, sy - 1, 2, 2);
  }
  if (start) {
    const [sx, sy] = toScreen(start[0], start[2]);
    ctx.beginPath();
    ctx.arc(sx, sy, 5, 0, 2 * Math.PI);
    ctx.strokeStyle = MAP_COLOURS.marker;
    ctx.lineWidth = 1.5;
    ctx.stroke();
  }
}

// You, in the middle, looking up.
function drawYou(ctx, half) {
  ctx.beginPath();
  ctx.moveTo(half, half - 9);
  ctx.lineTo(half + 6, half + 6);
  ctx.lineTo(half, half + 2);
  ctx.lineTo(half - 6, half + 6);
  ctx.closePath();
  ctx.fillStyle = MAP_COLOURS.marker;
  ctx.fill();
}
