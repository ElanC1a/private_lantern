import { useT } from "../../i18n";
import CoverageMap, { coverageStroke, drawPath, MAP_COLOURS } from "../scan/CoverageMap";

// The Live scan's content of the shared map (components/scan/CoverageMap.jsx: the frame, colours,
// path and you, as in the AR scan). From the server's rough model:
//   - its points, faint, seen from above (the model is upright, +y up, but has no real scale: the
//     map is zoomed to fit the points around you),
//   - the path the phone took (where each frame was placed), a mark per placed frame, and where
//     the scan started,
//   - around the edge, which directions are filmed: solid green done, dashed red still missing
//     (CoverageMap.jsx coverageStroke). With a compass
//     the ring turns with the phone; without one (desktop) it stays put.

const MAX_DRAWN_POINTS = 4000;

export default function LiveMinimap({ points, path, pose, coverage, heading }) {
  const t = useT();
  return (
    <CoverageMap
      label={t("recording.map.live")}
      draw={(ctx, half) => draw(ctx, half, { points, path, pose, coverage, heading })}
    />
  );
}

function draw(ctx, half, { points, path, pose, coverage, heading }) {
  const ring = half - 6;
  if (pose) {
    const { centre, forward } = view(pose);
    const [px, , pz] = centre;
    const flat = Math.hypot(forward[0], forward[2]) || 1;
    const fx = forward[0] / flat;
    const fz = forward[2] / flat;
    // Zoom: most points around you inside the ring (the model's units are arbitrary).
    const step = Math.max(1, Math.floor(points.length / MAX_DRAWN_POINTS));
    const distances = [];
    for (let i = 0; i < points.length; i += step) distances.push(Math.hypot(points[i][0] - px, points[i][2] - pz));
    distances.sort((a, b) => a - b);
    const reach = distances[Math.floor(distances.length * 0.9)] || 1;
    const k = (ring - 8) / reach;
    const toScreen = (x, z) => {
      const dx = x - px;
      const dz = z - pz;
      return [half + (dx * -fz + dz * fx) * k, half - (dx * fx + dz * fz) * k]; // right = (-fz, fx), as on the AR map
    };

    ctx.fillStyle = MAP_COLOURS.faint;
    for (let i = 0; i < points.length; i += step) {
      const [sx, sy] = toScreen(points[i][0], points[i][2]);
      ctx.fillRect(sx - 1, sy - 1, 2, 2);
    }

    drawPath(ctx, toScreen, { path, frames: path, start: path[0] ?? null });
  }

  // Directions around the edge: sector s covers compass headings s·30° to (s+1)·30°, drawn where
  // that direction is relative to the way the phone looks.
  const n = coverage.length;
  const turned = heading ?? 0;
  for (let s = 0; s < n; s++) {
    const a0 = (((s + 0.08) * 360) / n - turned) * (Math.PI / 180) - Math.PI / 2;
    const a1 = (((s + 0.92) * 360) / n - turned) * (Math.PI / 180) - Math.PI / 2;
    ctx.beginPath();
    ctx.arc(half, half, ring, a0, a1);
    ctx.lineCap = "round";
    coverageStroke(ctx, coverage[s], false);
    ctx.stroke();
  }
}

// Camera centre and viewing direction in the model, from a COLMAP cam_from_world [R | t]:
// centre -Rᵀt, forward Rᵀ(0, 0, 1).
function view({ cam_from_world: m }) {
  const centre = [0, 1, 2].map((i) => -(m[0][i] * m[0][3] + m[1][i] * m[1][3] + m[2][i] * m[2][3]));
  const forward = [m[2][0], m[2][1], m[2][2]];
  return { centre, forward };
}
