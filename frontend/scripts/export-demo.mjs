// Packs the demo rooms from a local backend into static files, so the built-in examples
// (mocks/scans.js) show real reconstructions without a backend. The rooms come from backend/reconstruction/demo_rooms.py, whose `run` leaves a manifest
// of their scans and comparisons. Per room, the files mirror what the API serves for a pair:
//
//   public/demo/<room>/comparison.json            GET /api/comparisons/{id}
//   public/demo/<room>/{before,after}/model.json  GET /api/scans/{id}/model   (rounded to 0.1 mm)
//   public/demo/<room>/{before,after}/preview.bin GET /api/scans/{id}/preview (colours, normals)
//   public/demo/<room>/{before,after}/cameras.json + photos/
//                                                 GET /api/scans/{id}/cameras and /frames/{name},
//                                                 every Nth frame
//   public/demo/<room>/{before,after}/surface.lsm  the surface mesh, if there is one (see below)
//
// The server no longer builds surface meshes (the step was removed in Dec).
// A scan directory that still has one (surface/mesh.bin) is copied as it is; otherwise the mesh
// already exported for the same scan is kept. A scan with neither gets none.
//
// and src/mocks/demoRooms.json holds the numbers the scan list shows (frames, points, changes).
//
// Usage, from frontend/:
//   node scripts/export-demo.mjs ../backend/data/demo_rooms/manifest.json [--scans ../backend/data/scans]
//        [--photo-every 3]
// It replaces public/demo/ as a whole: restart a running `npm run dev`, which does not notice.
import { copyFileSync, existsSync, mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { parseArgs } from "node:util";

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    scans: { type: "string" },
    "photo-every": { type: "string", default: "3" },
  },
});
const manifestPath = positionals[0];
if (!manifestPath) {
  console.error("usage: node scripts/export-demo.mjs <manifest.json> [--scans dir] [--photo-every n]");
  process.exit(2);
}
const backendData = join(dirname(manifestPath), "..");
const scansDir = values.scans ?? join(backendData, "scans");
const photoEvery = Number(values["photo-every"]);
const readJson = (path) => JSON.parse(readFileSync(path, "utf8"));
const readJsonIf = (path) => (existsSync(path) ? readJson(path) : null);

const manifest = readJson(manifestPath);
// The surfaces exported before, by scan id: public/demo/ is replaced as a whole below.
const exportedSurfaces = {};
for (const room of Object.keys(manifest)) {
  const old = readJsonIf(join("public/demo", room, "comparison.json"));
  for (const which of ["before", "after"]) {
    const file = join("public/demo", room, which, "surface.lsm");
    if (old?.[which] && existsSync(file)) exportedSurfaces[old[which]] = readFileSync(file);
  }
}
rmSync("public/demo", { recursive: true, force: true });
const summary = {};

for (const [room, ids] of Object.entries(manifest)) {
  const comparison = readJson(join(backendData, "comparisons", `${ids.comparison}.json`));
  if (comparison.status !== "ok") throw new Error(`${room}: the comparison is ${comparison.status}, not ok.`);
  const base = join("public/demo", room);
  mkdirSync(base, { recursive: true });
  writeFileSync(join(base, "comparison.json"), JSON.stringify(comparison));
  const kinds = comparison.changes.map((c) => c.kind);
  summary[room] = { changes: Object.fromEntries(["moved", "missing", "new"].map((k) => [k, kinds.filter((x) => x === k).length])) };

  for (const which of ["before", "after"]) {
    const scan = join(scansDir, comparison[which]);
    const out = join(base, which);
    mkdirSync(join(out, "photos"), { recursive: true });

    const result = readJson(join(scan, "status.json")).result;

    const round = (v) => Math.round(v * 1e4) / 1e4;
    const model = readJson(join(scan, "room_model.json"));
    writeFileSync(join(out, "model.json"), JSON.stringify({ ...model, points: model.points.map((p) => p.map(round)) }));
    copyFileSync(join(scan, "preview", "points.bin"), join(out, "preview.bin"));

    const { cameras } = readJson(join(scan, "cameras.json"));
    const kept = cameras.filter((_, i) => i % photoEvery === 0);
    for (const c of kept) copyFileSync(join(scan, "photos", c.name), join(out, "photos", c.name));
    writeFileSync(join(out, "cameras.json"), JSON.stringify({ cameras: kept }));
    const surfaceState = readJsonIf(join(scan, "surface", "status.json"));
    if (surfaceState?.status === "ok" && existsSync(join(scan, "surface", "mesh.bin"))) copyFileSync(join(scan, "surface", "mesh.bin"), join(out, "surface.lsm"));
    else if (exportedSurfaces[comparison[which]]) writeFileSync(join(out, "surface.lsm"), exportedSurfaces[comparison[which]]);
    else console.warn(`${room} ${which}: no surface mesh (the viewer still offers its Surface look, which then fails to load).`);

    summary[room][which] = { frames: result.num_frames, registered: result.num_registered, points: model.points.length };
    const mb = (file) => (statSync(join(out, file)).size / 1e6).toFixed(1);
    const surface = existsSync(join(out, "surface.lsm")) ? `, surface ${mb("surface.lsm")} MB` : "";
    console.log(`${room} ${which}: ${model.points.length} points, ${kept.length}/${cameras.length} photos${surface}`);
  }
  console.log(`${room}: ${JSON.stringify(summary[room].changes)}`);
}
writeFileSync("src/mocks/demoRooms.json", JSON.stringify(summary, null, 2) + "\n");
