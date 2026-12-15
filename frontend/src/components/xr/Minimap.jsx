import { useT } from "../../i18n";
import CoverageMap, { coverageCell, coverageStroke, drawPath, MAP_COLOURS } from "../scan/CoverageMap";

// The AR scan's content of the shared map (components/scan/CoverageMap.jsx: the frame, colours,
// path and you), drawn a few times a second from roomMap.snapshot():
//   - walls and furniture from depth: a green square once a keyframe filmed them, a red outline
//     while not, floor-level points faint,
//   - with WebXR's wall planes: the walls as lines, strip by strip solid green filmed, dashed red
//     missing, the wall to film next thicker; without: the directions around the walk (the
//     coverage sectors) as an arc, drawn the same way,
//   - the path walked, the keyframes on it, and where the scan started.
// Without depth only the arc, the path and the keyframes show: still enough to see what is missing.

export default function Minimap({ snapshot, pose, target }) {
  const t = useT();
  if (!snapshot || !pose) return null;
  return <CoverageMap label={t("recording.map.xr")} draw={(ctx, half) => draw(ctx, half, snapshot, pose, target)} />;
}

function draw(ctx, half, snapshot, pose, target) {
  const { coverage } = snapshot;
  const [px, , pz] = pose.position;
  const flat = Math.hypot(pose.forward[0], pose.forward[2]) || 1;
  const fx = pose.forward[0] / flat;
  const fz = pose.forward[2] / flat;
  // Fit the surroundings: the coverage circle around the middle of the walk and most walls seen.
  const walls = snapshot.cells.filter((c) => c.wall).map((c) => Math.hypot(c.x - px, c.z - pz)).sort((a, b) => a - b);
  const reach = Math.max(Math.hypot(coverage.centre[0] - px, coverage.centre[1] - pz) + coverage.radius, walls[Math.floor(walls.length * 0.9)] ?? 0);
  const k = Math.min(60, Math.max(12, (half - 10) / Math.max(reach, 0.5))); // pixels per metre
  const toScreen = (x, z) => {
    const dx = x - px;
    const dz = z - pz;
    return [half + (dx * -fz + dz * fx) * k, half - (dx * fx + dz * fz) * k]; // right = (-fz, fx)
  };

  // cells
  const size = Math.max(2, snapshot.cell * k);
  for (const cell of snapshot.cells) {
    const [sx, sy] = toScreen(cell.x, cell.z);
    if (cell.wall) {
      coverageCell(ctx, sx, sy, size, cell.filmed);
      continue;
    }
    ctx.fillStyle = MAP_COLOURS.faint;
    ctx.fillRect(sx - size / 2, sy - size / 2, size, size);
  }

  // walls from WebXR's planes, strip by strip
  if (coverage.mode === "walls") {
    ctx.lineCap = "butt";
    coverage.walls.forEach((wall, w) => {
      const count = wall.bins.length;
      for (let b = 0; b < count; b++) {
        const t0 = b / count;
        const t1 = (b + 1) / count;
        const [x0, y0] = toScreen(wall.a[0] + t0 * (wall.b[0] - wall.a[0]), wall.a[1] + t0 * (wall.b[1] - wall.a[1]));
        const [x1, y1] = toScreen(wall.a[0] + t1 * (wall.b[0] - wall.a[0]), wall.a[1] + t1 * (wall.b[1] - wall.a[1]));
        ctx.beginPath();
        ctx.moveTo(x0, y0);
        ctx.lineTo(x1, y1);
        coverageStroke(ctx, wall.filmed[b], w === target);
        ctx.stroke();
      }
    });
  }

  // coverage arc around the middle of the walk (without wall planes)
  const n = coverage.mode === "walls" ? 0 : coverage.sectors.length;
  for (let s = 0; s < n; s++) {
    ctx.beginPath();
    for (let step = 0; step <= 6; step++) {
      const angle = ((s + 0.08 + (0.84 * step) / 6) / n) * 2 * Math.PI - Math.PI;
      const [sx, sy] = toScreen(coverage.centre[0] + Math.sin(angle) * coverage.radius, coverage.centre[1] - Math.cos(angle) * coverage.radius);
      if (step === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    }
    ctx.lineCap = "round";
    coverageStroke(ctx, coverage.sectors[s], s === target);
    ctx.stroke();
  }

  drawPath(ctx, toScreen, { path: snapshot.path, frames: snapshot.views.map((v) => v.position), start: snapshot.start });
}
