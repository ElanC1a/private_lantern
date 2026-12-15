// Demo scans: single scans of the built-in example rooms, put together in the browser as the
// zips "Download scan" makes ("roomreset-scan" bundles, backend/api/bundle.py), so that My scans can
// import them as real scans on the server (api/demoScans.js) and compare them like any other.
//
// Everything comes from the files the app already ships for the example rooms
// (public/demo/<room>/<before|after>/, scripts/export-demo.mjs), nothing extra is in the repo:
//
//   bundle.json            the manifest: an Upload scan, ok, named as below
//   status.json            ok; as many frames as there are photos, all placed
//   room_model.json        model.json as it is (the model the comparison reads)
//   points.ply             the same points, coloured from the preview (binary, as reconstruction
//                          writes it, without normals: the preview's are in another frame)
//   preview/points.bin     preview.bin as it is, and preview/info.json for it (the final preview:
//                          the viewer's colours and normals)
//   cameras.json, photos/  as they are (the viewer's photos)
//   frames/frame_00000.jpg …  the photos again, one frame each (every bundle has its frames)
//
// No imports but the zip writer, and the files are read through `read`, so
// scripts/test-demo-bundle.mjs builds the same zips in node.
import { storedZip } from "../utils/zipWriter.js";

// The demo scans My scans offers, in the order they are added. Two of one room, before and after
// furniture was moved (their comparison finds the changes, backend/benchmarks/demo_truth.json),
// and one of another room, which cannot be compared with them ("Not enough shared structure").
// `order`: the before is listed as older than the after, so a drop compares them that way round.
// `name` goes in the zip; My scans names it by `nameKey` in the chosen language (api/demoScans.js).
export const DEMO_SCANS = [
  { key: "seminar-room/before", room: "seminar-room", which: "before", order: 0, name: "Demo · Seminar room (before)", nameKey: "scans.demoName.seminarBefore" },
  { key: "seminar-room/after", room: "seminar-room", which: "after", order: 1, name: "Demo · Seminar room (chairs moved, crate added)", nameKey: "scans.demoName.seminarAfter" },
  { key: "lecture-hall/before", room: "lecture-hall", which: "before", order: 2, name: "Demo · Lecture hall", nameKey: "scans.demoName.lectureHall" },
];

const MINUTE = 60_000;

// When a demo scan counts as made: a minute apart in DEMO_SCANS order, ending now, and always
// before the later scans of its room that are listed already (and after the earlier ones), so the
// pair compares before → after however it was added. `listed`: the demo scan entries in My scans
// ({ demo: key, createdAt }). An ISO date.
export function demoCreatedAt(spec, listed, now = Date.now()) {
  const last = Math.max(...DEMO_SCANS.map((s) => s.order));
  let at = now - (last - spec.order) * MINUTE;
  for (const entry of listed) {
    const other = DEMO_SCANS.find((s) => s.key === entry.demo);
    if (!other || other.room !== spec.room || other.key === spec.key) continue;
    const time = new Date(entry.createdAt).getTime();
    if (other.order > spec.order && at >= time) at = time - (other.order - spec.order) * MINUTE;
    if (other.order < spec.order && at <= time) at = time + (spec.order - other.order) * MINUTE;
  }
  return new Date(at).toISOString();
}

// The zip of one demo scan, as a Blob. `read(path)` resolves to the bytes (Uint8Array) of a file
// under public/demo/, e.g. "seminar-room/before/model.json".
export async function demoBundle(spec, read, date = new Date()) {
  return storedZip(await demoFiles(spec, read, date), date);
}

// The files of that zip: [{ name, data }], bundle.json first (as the export has it).
export async function demoFiles(spec, read, date = new Date()) {
  const base = `${spec.room}/${spec.which}`;
  const decoder = new TextDecoder();
  const [model, preview, cameraBytes] = await Promise.all([read(`${base}/model.json`), read(`${base}/preview.bin`), read(`${base}/cameras.json`)]);
  const points = JSON.parse(decoder.decode(model)).points;
  const { cameras } = JSON.parse(decoder.decode(cameraBytes));
  const photos = await Promise.all(cameras.map((camera) => read(`${base}/photos/${camera.name}`)));
  const frames = photos.length;

  const status = { status: "ok", result: { status: "ok", error: null, num_frames: frames, num_registered: frames, num_points: points.length } };
  const manifest = {
    format: "roomreset-scan",
    version: 1,
    scan_id: `demo-${spec.room}-${spec.which}`,
    mode: "Upload",
    status: "ok",
    name: spec.name,
    exported_at: date.toISOString().replace(/\.\d+Z$/, "+00:00"),
  };
  const version = new DataView(preview.buffer, preview.byteOffset, preview.byteLength).getUint32(4, true);
  const info = { version, source: "final", calibration_pass: 0, num_frames: frames, num_points: points.length };
  const json = (value) => JSON.stringify(value, null, 2);
  return [
    { name: "bundle.json", data: json(manifest) },
    { name: "status.json", data: json(status) },
    { name: "room_model.json", data: model },
    { name: "points.ply", data: pointsPly(points, previewColours(preview, points.length)) },
    { name: "preview/info.json", data: json(info) },
    { name: "preview/points.bin", data: preview },
    { name: "cameras.json", data: cameraBytes },
    ...cameras.map((camera, i) => ({ name: `photos/${camera.name}`, data: photos[i] })),
    ...photos.map((photo, i) => ({ name: `frames/frame_${String(i).padStart(5, "0")}.jpg`, data: photo })),
  ];
}

// The point colours of a final preview (reconstruction/preview.py: "LPV1", version, N, M, N × 3
// float32 positions, M × 3 float32 camera centres, N × 3 uint8 colours, …), or null when it does
// not hold `count` points.
export function previewColours(preview, count) {
  const view = new DataView(preview.buffer, preview.byteOffset, preview.byteLength);
  if (preview.byteLength < 16 || view.getUint32(0, true) !== 0x3156504c) return null; // "LPV1"
  const n = view.getUint32(8, true);
  const m = view.getUint32(12, true);
  const start = 16 + 12 * n + 12 * m;
  if (n !== count || start + 3 * n > preview.byteLength) return null;
  return preview.subarray(start, start + 3 * n);
}

// A binary little-endian PLY of the points (x, y, z float; red, green, blue uchar), as
// backend/twin/scan.py reads points.ply. Grey where there are no colours.
export function pointsPly(points, colours) {
  const header = new TextEncoder().encode(
    `ply\nformat binary_little_endian 1.0\nelement vertex ${points.length}\n` +
      "property float x\nproperty float y\nproperty float z\n" +
      "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n",
  );
  const out = new Uint8Array(header.length + 15 * points.length);
  out.set(header);
  const view = new DataView(out.buffer);
  points.forEach(([x, y, z], i) => {
    const at = header.length + 15 * i;
    view.setFloat32(at, x, true);
    view.setFloat32(at + 4, y, true);
    view.setFloat32(at + 8, z, true);
    out[at + 12] = colours ? colours[3 * i] : 160;
    out[at + 13] = colours ? colours[3 * i + 1] : 160;
    out[at + 14] = colours ? colours[3 * i + 2] : 160;
  });
  return out;
}
