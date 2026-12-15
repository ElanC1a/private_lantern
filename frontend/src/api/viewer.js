// Backend calls for viewing one scan (a comparison of two scans, or a single scan, see getScan).
//
//   getScan(id)       → name, date, status, change counts   (an entry of library.js, or an example)
//   getScanModel(id)  → { before, after, changes, metric, cameras, surfaces, room }  for the 3D viewer
//
// Real pairs: GET /api/comparisons/{id} gives the changes and `after_to_before`, the transform
// that places the after model in the before model's coordinates; GET /api/scans/{id}/model gives
// each model's points. Colours and normals come from the scan's final preview (same points, same
// order, see backend/reconstruction/preview.py), the photos and where they were taken from
// GET /api/scans/{id}/cameras. Scans processed before those existed are shaded by height and
// have no photos. The built-in examples that are ready are real pairs of synthetic rooms, as static
// files (see demoSource); only they have surface meshes (the server no longer builds them).
import { MOCK_SCANS } from "../mocks/scans";
import { API_URL } from "./config";
import { get } from "./http";
import { decodePreview, getPreview } from "./live";
import { comparisonsOf, findPair, findScan, getPairStatus, getScanStatus, pendingScans, scanName } from "./library";
import { withExampleName } from "./names";
import { translate } from "../i18n";

// A single scan (Upload, Live or AR; kind "single", see library.js getScanStatus) has no comparison: the
// viewer shows its one model, and while it is processing its preview, growing step by step.
export async function getScan(id) {
  const example = MOCK_SCANS.find((s) => s.id === id);
  if (example) return { ...withExampleName(example), example: true };
  const { pair, single } = await find(id);
  if (single) return { id, name: scanName(single), createdAt: single.createdAt, sizeMb: 0, progress: null, error: null, ...(await getScanStatus(single)) };
  // The id may change: a waiting comparison is listed under the server's id once it starts.
  return { id, name: pair.name, createdAt: pair.createdAt, sizeMb: pair.sizeMb, changes: null, progress: null, error: null,
    before: pair.before, after: pair.after, ...(await getPairStatus(pair)) };
}

export async function getScanModel(id) {
  const example = MOCK_SCANS.find((s) => s.id === id);
  if (example?.demo) return placePair(await loadDemoPair(example.demo));
  if (example) throw new Error(translate("viewer.api.noModel"));
  const { pair, single } = await find(id);
  if (single) return loadSingle(single.id);
  return placePair(await loadPair(apiSource(pair)));
}

// What /scans/<id> shows: a pair (pairFor), or one AR or Live scan this browser remembers. An id
// that is neither, e.g. a scan's link opened on another device, is shown as a scan on its own.
async function find(id) {
  if (findPair(id)) return { pair: findPair(id) };
  if (findScan(id)) return { single: findScan(id) };
  try {
    return { pair: await pairFor(id) };
  } catch (err) {
    if (err.message !== "Scan not found") throw err;
    return { single: { id, mode: null, createdAt: null } }; // GET /api/scans/{id} says if it exists
  }
}

// One scan's model for the viewer, in the shape placePair gives (so RoomViewer draws it as a
// pair's "before"): points with the colours of its final preview, and its photos.
async function loadSingle(id) {
  const scan = `/api/scans/${id}`;
  const optional = (promise) => promise.catch(() => null);
  const [model, look, cameras] = await Promise.all([get(`${scan}/model`), optional(getPreview(id)), optional(get(`${scan}/cameras`))]);
  const view = displayTransform(measured(model));
  const points = cloud(model.points.map(view), looks(model.points, look, IDENTITY), tiersOf(model));
  const photos = photoCameras((name) => `${API_URL}${scan}/frames/${encodeURIComponent(name)}`, cameras, view, IDENTITY);
  return {
    before: points,
    after: points,
    changes: [],
    metric: false,
    cameras: { before: photos, after: photos },
    surfaces: { before: null, after: null },
    room: roomBox(measured(model).map(view)),
    view, // the scan's coordinates → the viewer's (its scale turns lengths back, see ScanViewer)
  };
}

export function loadDemoPair(name) {
  return loadPair(demoSource(name));
}

export function loadBenchmarkPair(capture) {
  const before = { points: capture.before };
  return {
    before, after: { points: capture.after },
    comparison: { after_to_before: capture.after_to_before },
    view: displayTransform(before.points),
  };
}

// Where a pair's data comes from: the API, or the static copy of one pair that the built-in demo
// uses (public/demo/<name>/, written by scripts/export-demo.mjs; same contents, same formats).
function apiSource(pair) {
  const scan = (which) => `/api/scans/${pair[which]}`;
  return {
    comparison: () => get(`/api/comparisons/${pair.comparison}`),
    model: (which) => get(`${scan(which)}/model`),
    preview: (which) => getPreview(pair[which]),
    cameras: (which) => get(`${scan(which)}/cameras`),
    photoUrl: (which, name) => `${API_URL}${scan(which)}/frames/${encodeURIComponent(name)}`,
    surfaceUrl: async () => null, // only the built-in examples have surface meshes
  };
}

function demoSource(name) {
  const base = `${import.meta.env.BASE_URL}demo/${name}`;
  const file = (path) => fetch(`${base}/${path}`).then((res) => (res.ok ? res : Promise.reject(new Error(`HTTP ${res.status}`))));
  return {
    comparison: () => file("comparison.json").then((res) => res.json()),
    model: (which) => file(`${which}/model.json`).then((res) => res.json()),
    preview: (which) => file(`${which}/preview.bin`).then((res) => res.arrayBuffer()).then(decodePreview),
    cameras: (which) => file(`${which}/cameras.json`).then((res) => res.json()),
    photoUrl: (which, name) => `${base}/${which}/photos/${encodeURIComponent(name)}`,
    surfaceUrl: async (which) => `${base}/${which}/surface.lsm`,
  };
}

async function loadPair(source) {
  const comparison = await source.comparison();
  const optional = (promise) => promise.catch(() => null);
  const [before, after, beforeLook, afterLook, beforeCameras, afterCameras, beforeSurface, afterSurface] = await Promise.all([
    source.model("before"),
    source.model("after"),
    optional(source.preview("before")),
    optional(source.preview("after")),
    optional(source.cameras("before")),
    optional(source.cameras("after")),
    optional(source.surfaceUrl("before")),
    optional(source.surfaceUrl("after")),
  ]);
  return { source, comparison, before, after, beforeLook, afterLook, beforeCameras, afterCameras,
    beforeSurface, afterSurface, view: displayTransform(measured(before)) };
}

// A benchmark can place the same loaded scans with several measured transforms.
export function placePair(pair, comparison = pair.comparison) {
  const { source, before, after, beforeLook, afterLook, beforeCameras, afterCameras,
    beforeSurface, afterSurface, view } = pair;
  const { scale, rotation, translation } = comparison.after_to_before;
  const toBefore = (p) => add(scaleBy(scale, multiply(rotation, p)), translation);
  const afterPoints = after.points.map(toBefore);

  // Reconstructions have no real-world scale, and the viewer is set up for a room of about 8 m
  // with its floor at y = 0. Scale and shift both models (and the changes) to that, the same way.
  const changes = comparison.changes.map((c) => ({
    ...c,
    position: view(c.position),
    previous_position: c.previous_position ? view(c.previous_position) : null,
  }));
  const identity = IDENTITY;
  const toViewer = {
    before: { linear: scaleMatrix(view.scale, identity), translation: view.offset },
    after: { linear: scaleMatrix(view.scale * scale, rotation), translation: add(scaleBy(view.scale, translation), view.offset) },
  };
  return {
    before: cloud(before.points.map(view), looks(before.points, beforeLook, identity), tiersOf(before)),
    after: cloud(afterPoints.map(view), looks(after.points, afterLook, rotation), tiersOf(after)),
    changes,
    metric: false,
    cameras: {
      before: photoCameras((name) => source?.photoUrl("before", name), beforeCameras, (p) => view(p), identity),
      after: photoCameras((name) => source?.photoUrl("after", name), afterCameras, (p) => view(toBefore(p)), rotation),
    },
    // The surface meshes, with the map from each scan's model coordinates to the viewer's:
    // viewer = linear · model + translation (the same as for the points).
    surfaces: { before: beforeSurface && { url: beforeSurface, ...toViewer.before }, after: afterSurface && { url: afterSurface, ...toViewer.after } },
    room: roomBox(measured(before).map(view)),
    view, // before-scan coordinates → the viewer's (the twin's boxes use it too)
  };
}

// Colours and normals of a model's points from its final preview, if that preview holds the
// same points (in the preview's own frame: a turn, a scale and a shift away). `rotation` turns
// the normals on into the viewer's frame. Null when they do not match.
function looks(points, preview, rotation) {
  if (!preview || preview.positions.length !== points.length * 3 || !preview.colors.some((c) => c !== 0)) return null;
  const fit = similarityFit(points, preview.positions);
  if (!fit) return null;
  const colors = Float32Array.from(preview.colors, (c) => c / 255);
  let normals = null;
  if (preview.normals) {
    normals = new Float32Array(preview.normals.length);
    const turn = matmul(rotation, transpose(fit)); // preview frame → model frame → viewer frame
    for (let i = 0; i < points.length; i++) normals.set(multiply(turn, [preview.normals[3 * i], preview.normals[3 * i + 1], preview.normals[3 * i + 2]]), 3 * i);
  }
  return { colors, normals };
}

// The rotation R with preview ≈ s · R · model + t, or null if the two are not the same points
// (the residual is checked). Not only about the vertical: an AR scan's model is levelled by the
// phone's gravity, but its final preview by the cameras' average "up" (backend preview.py runs
// upright_transform on it again), so the two differ by a tilt of a few degrees, and a turn about
// +y alone left every AR scan without its colours. The points correspond one to one, so the
// least-squares linear map M = Σ b·aᵀ (Σ a·aᵀ)⁻¹ (a, b: centred model and preview points) is
// that similarity: s = ∛det M, R = M / s, accepted only if R is a rotation and the points fit.
function similarityFit(points, previewPositions) {
  const n = points.length;
  if (n < 4) return null;
  const ma = [0, 0, 0];
  const mb = [0, 0, 0];
  for (let i = 0; i < n; i++) {
    for (let k = 0; k < 3; k++) {
      ma[k] += points[i][k] / n;
      mb[k] += previewPositions[3 * i + k] / n;
    }
  }
  const centred = (i) => [points[i][0] - ma[0], points[i][1] - ma[1], points[i][2] - ma[2]];
  const target = (i) => [previewPositions[3 * i] - mb[0], previewPositions[3 * i + 1] - mb[1], previewPositions[3 * i + 2] - mb[2]];
  const aa = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
  const ba = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
  for (let i = 0; i < n; i++) {
    const a = centred(i);
    const b = target(i);
    for (let r = 0; r < 3; r++) {
      for (let c = 0; c < 3; c++) {
        aa[r][c] += a[r] * a[c];
        ba[r][c] += b[r] * a[c];
      }
    }
  }
  const inverse = invert(aa);
  if (!inverse) return null; // the points lie in a plane or a line
  const M = matmul(ba, inverse);
  const det = determinant(M);
  if (!(det > 0)) return null; // a mirror image is not the same model
  const scale = Math.cbrt(det);
  const R = scaleMatrix(1 / scale, M);
  const RRt = matmul(R, transpose(R));
  if (RRt.some((row, r) => row.some((v, c) => Math.abs(v - (r === c ? 1 : 0)) > 1e-3))) return null; // stretched: not a turn
  let spread = 0;
  let error = 0;
  for (let i = 0; i < n; i++) {
    const a = centred(i);
    const b = target(i);
    const placed = scaleBy(scale, multiply(R, a));
    spread += placed[0] ** 2 + placed[1] ** 2 + placed[2] ** 2;
    error += (placed[0] - b[0]) ** 2 + (placed[1] - b[1]) ** 2 + (placed[2] - b[2]) ** 2;
  }
  return Math.sqrt(error / n) < 0.01 * Math.sqrt(spread / n) ? R : null;
}

// The photos of one scan, placed in the viewer's frame. `place` maps a model position there and
// `rotation` turns the model's directions there (the display transform only scales and shifts).
function photoCameras(photoUrl, json, place, rotation) {
  if (!json?.cameras?.length) return [];
  return json.cameras.map((c) => ({
    name: c.name,
    url: photoUrl(c.name),
    position: place(c.position),
    rotation: matmul(rotation, c.rotation), // columns: the camera's right, down, forward
    width: c.width,
    height: c.height,
    focal: c.focal,
    principal_point: c.principal_point,
  }));
}

// The pair: from this browser's history, or else found on the server by its comparison's id
// (pairs made with "Compare"), its two scans (the link of a comparison that was still waiting
// for a scan, library.js pendingId) or its before scan (Upload pairs).
async function pairFor(id) {
  const pair = findPair(id);
  if (pair) return pair;
  const pending = pendingScans(id);
  if (pending) {
    // Not started yet: getPairStatus starts it once both scans are ok, as in the browser that asked.
    const started = (await comparisonsOf(pending.before, pending.after)).find((c) => c.before === pending.before && c.after === pending.after && c.status !== "failed");
    const scans = await Promise.all([get(`/api/scans/${pending.before}`), get(`/api/scans/${pending.after}`)]).catch(() => null);
    if (!started && !scans) throw new Error("Scan not found");
    return { id: started?.id ?? id, name: translate("viewer.api.comparison"), createdAt: started?.created_at ?? null, sizeMb: 0, ...pending, comparison: started?.id ?? null, videos: {} };
  }
  // A comparison's id, else a scan that is the before of one (newest first). The server lists only
  // the comparisons of one scan, never all of them.
  const notFound = (err) => {
    if (err.status === 404) return null;
    throw err;
  };
  const comparison =
    (await get(`/api/comparisons/${encodeURIComponent(id)}`).catch(notFound)) ??
    (await get(`/api/comparisons?scan=${encodeURIComponent(id)}`)).find((c) => c.before === id);
  if (!comparison) throw new Error("Scan not found");
  return { id, name: comparison.name ?? translate("viewer.api.scan"), createdAt: comparison.created_at, sizeMb: 0, before: comparison.before, after: comparison.after, comparison: comparison.id, videos: {} };
}

function displayTransform(points) {
  const axis = (k) => Float32Array.from(points, (p) => p[k]).sort();
  const at = (sorted, q) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? 0;
  const [x, y, z] = [0, 1, 2].map(axis);
  const floor = at(y, 0.02);
  const centre = [(at(x, 0.05) + at(x, 0.95)) / 2, (at(z, 0.05) + at(z, 0.95)) / 2];
  const extent = Math.max(at(x, 0.95) - at(x, 0.05), at(z, 0.95) - at(z, 0.05)) || 1;
  const s = 7 / extent;
  const view = ([px, py, pz]) => [(px - centre[0]) * s, (py - floor) * s, (pz - centre[1]) * s];
  view.scale = s; // view(p) = scale · p + offset
  view.offset = [-centre[0] * s, -floor * s, -centre[1] * s];
  return view;
}

// The room in the viewer's frame, from its points: floor at y = 0, `ceiling` its height, and
// the extent on the floor (a little past the walls).
function roomBox(points) {
  const axis = (k) => Float32Array.from(points, (p) => p[k]).sort();
  const at = (sorted, q) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? 0;
  const [x, y, z] = [0, 1, 2].map(axis);
  const margin = 0.1 * Math.max(at(x, 0.99) - at(x, 0.01), at(z, 0.99) - at(z, 0.01));
  return { min: [at(x, 0.01) - margin, at(z, 0.01) - margin], max: [at(x, 0.99) + margin, at(z, 0.99) + margin], margin, ceiling: at(y, 0.98) };
}

// The viewer's point cloud format: real colours and normals if the scan has them, else shaded by
// height (floor dark, ceiling light).
function cloud(points, look, tiers = null) {
  const positions = new Float32Array(points.length * 3);
  points.forEach(([x, y, z], i) => positions.set([x, y, z], 3 * i));
  if (look) return { positions, colors: look.colors, normals: look.normals, tiers };
  const colors = new Float32Array(points.length * 3);
  points.forEach(([, y], i) => {
    const t = Math.max(0, Math.min(1, y / 3));
    colors.set([0.35 + 0.5 * t, 0.4 + 0.5 * t, 0.5 + 0.45 * t], 3 * i);
  });
  return { positions, colors, normals: null, tiers };
}

// The points the view is framed on (displayTransform, roomBox): without those an AR scan only
// filled holes with (tiersOf), which reach further out and below the floor.
function measured(model) {
  const tiers = model.point_tiers;
  if (!Array.isArray(tiers) || tiers.length !== model.points.length) return model.points;
  const core = model.points.filter((_, i) => tiers[i] === 0);
  return core.length ? core : model.points;
}

// How each point of an AR scan's model was measured (RoomModel.point_tiers: 0 core, 1 gap,
// 2 last resort, see backend/reconstruction/xr/depth.py), as a Float32Array for the point shader,
// or null when the model has none (other scans, or AR scans processed before 8 Dec 2026) or they do
// not match its points. All core: null too, nothing to draw differently.
function tiersOf(model) {
  const tiers = model.point_tiers;
  if (!Array.isArray(tiers) || tiers.length !== model.points.length || !tiers.some((t) => t > 0)) return null;
  return Float32Array.from(tiers);
}

const IDENTITY = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
];
const multiply = (m, [x, y, z]) => [0, 1, 2].map((r) => m[r][0] * x + m[r][1] * y + m[r][2] * z);
const matmul = (a, b) => a.map((row) => [0, 1, 2].map((j) => row[0] * b[0][j] + row[1] * b[1][j] + row[2] * b[2][j]));
const transpose = (m) => [0, 1, 2].map((i) => [m[0][i], m[1][i], m[2][i]]);
const determinant = (m) =>
  m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
// The inverse of a 3×3 matrix (its adjugate over the determinant), or null if it has none.
function invert(m) {
  const det = determinant(m);
  const size = Math.max(...m.flat().map(Math.abs));
  if (!size || Math.abs(det) < 1e-12 * size ** 3) return null;
  const at = (r, c) => m[(r + 3) % 3][(c + 3) % 3];
  // cofactor (r, c) via cyclic indices; the adjugate is its transpose
  const cofactor = (r, c) => at(r + 1, c + 1) * at(r + 2, c + 2) - at(r + 1, c + 2) * at(r + 2, c + 1);
  return [0, 1, 2].map((r) => [0, 1, 2].map((c) => cofactor(c, r) / det));
}
const scaleBy = (s, v) => v.map((c) => s * c);
const scaleMatrix = (s, m) => m.map((row) => scaleBy(s, row));
const add = (a, b) => a.map((c, i) => c + b[i]);
