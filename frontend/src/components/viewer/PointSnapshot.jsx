import { useEffect, useRef, useState } from "react";
import { getPreview } from "../../api/live";
import { useLocale, useT } from "../../i18n";
import StateRoom from "../room/StateRoom";

// A still picture of one scan's newest preview (GET /api/scans/{id}/preview), seen from above a
// front corner like the room drawings (components/room/pointRoom.js): its points as small dots in
// their own colours, on a 2D canvas. No WebGL, so two of them side by side cost little, on any
// phone. Used where a scan has no 3D view of its own to show: the two scans of a comparison that
// failed. Without a preview, the bare room (StateRoom "empty") and `missing` say so.
const MAX_POINTS = 20000;

export default function PointSnapshot({ scanId, version, label, missing }) {
  const t = useT();
  const locale = useLocale();
  const canvas = useRef(null);
  const [preview, setPreview] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!scanId) return;
    let cancelled = false;
    setFailed(false);
    getPreview(scanId).then(
      (p) => !cancelled && (p.positions.length ? setPreview(p) : setFailed(true)),
      () => !cancelled && setFailed(true),
    );
    return () => {
      cancelled = true;
    };
  }, [scanId, version]);

  useEffect(() => {
    if (preview && canvas.current) draw(canvas.current, preview);
  }, [preview]);

  if (!scanId || failed) {
    return (
      <figure className="snapshot snapshot-missing">
        <StateRoom kind="empty" />
        <figcaption className="snapshot-note">{missing ?? t("viewer.state.noPreview")}</figcaption>
      </figure>
    );
  }
  return (
    <div className="snapshot">
      <canvas
        ref={canvas}
        className="snapshot-canvas"
        role="img"
        aria-label={preview ? t("viewer.snapshot.label", { name: label, points: (preview.positions.length / 3).toLocaleString(locale) }) : t("viewer.snapshot.loading", { name: label })}
      />
    </div>
  );
}

function draw(element, { positions, colors }) {
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const width = element.clientWidth || 320;
  const height = element.clientHeight || 240;
  element.width = Math.round(width * dpr);
  element.height = Math.round(height * dpr);
  const ctx = element.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const total = positions.length / 3;
  const step = Math.max(1, Math.ceil(total / MAX_POINTS));
  const ink = getComputedStyle(element).color || "#181011";
  const coloured = colors?.some((c) => c !== 0);

  // Project like pointRoom.js: x to the right-back, z to the left-back, y up.
  const points = [];
  for (let i = 0; i < total; i += step) {
    const [x, y, z] = [positions[3 * i], positions[3 * i + 1], positions[3 * i + 2]];
    points.push({ sx: (x - z) * 0.866, sy: (x + z) * 0.5 - y, depth: x + z, i });
  }
  // Framed on the middle 96% of the points, so a few stray ones do not shrink the room.
  const at = (values, q) => values[Math.min(values.length - 1, Math.floor(q * values.length))];
  const xs = points.map((p) => p.sx).sort((a, b) => a - b);
  const ys = points.map((p) => p.sy).sort((a, b) => a - b);
  const [x0, x1, y0, y1] = [at(xs, 0.02), at(xs, 0.98), at(ys, 0.02), at(ys, 0.98)];
  const pad = 14;
  const scale = Math.min((width - 2 * pad) / (x1 - x0 || 1), (height - 2 * pad) / (y1 - y0 || 1));
  const ox = width / 2 - ((x0 + x1) / 2) * scale;
  const oy = height / 2 - ((y0 + y1) / 2) * scale;
  const dot = Math.max(1.2, Math.min(2.6, Math.sqrt((width * height) / points.length) * 0.35));

  points.sort((a, b) => a.depth - b.depth); // the far points first, the near ones over them
  for (const p of points) {
    ctx.fillStyle = coloured ? `rgb(${colors[3 * p.i]},${colors[3 * p.i + 1]},${colors[3 * p.i + 2]})` : ink;
    ctx.fillRect(ox + p.sx * scale - dot / 2, oy + p.sy * scale - dot / 2, dot, dot);
  }
}
