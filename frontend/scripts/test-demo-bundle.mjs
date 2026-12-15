// node --test scripts/test-demo-bundle.mjs: the demo scans' zips (api/demoBundle.js) are built
// from the files in public/demo/ as the page builds them, and hold what the server's import needs
// (backend/api/bundle.py): bundle.json, status.json that agrees with the frames, room_model.json,
// points.ply, the preview, cameras.json with its photos. The zip writer (utils/zipWriter.js) is
// read back with utils/zipIndex.js and checked byte for byte.
//
// BUNDLE_PYTHON=../backend/.venv/bin/python also imports each zip with the backend's own checks
// (open_bundle, then unpack and check_files into a temporary folder), as POST /api/scans/bundle does.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { crc32 as nodeCrc32 } from "node:zlib";
import { DEMO_SCANS, demoBundle, demoCreatedAt, pointsPly, previewColours } from "../src/api/demoBundle.js";
import { crc32, storedZip } from "../src/utils/zipWriter.js";
import { readStoredText, readZipIndex } from "../src/utils/zipIndex.js";

const publicDemo = fileURLToPath(new URL("../public/demo/", import.meta.url));
const read = async (path) => new Uint8Array(readFileSync(join(publicDemo, path)));
const text = async (blob, entry) => readStoredText(blob, entry, 64 * 1024 * 1024);

test("crc32 is the zip one", () => {
  assert.equal(crc32(new TextEncoder().encode("123456789")), 0xcbf43926);
  const bytes = new Uint8Array(100_000).map((_, i) => (i * 31) & 0xff);
  assert.equal(crc32(bytes), nodeCrc32(bytes));
});

test("a stored zip reads back: names, sizes and bytes", async () => {
  const files = [
    { name: "bundle.json", data: '{"a": 1}' },
    { name: "frames/frame_00000.jpg", data: new Uint8Array([0xff, 0xd8, 0xff, 1, 2, 3]) },
    { name: "Ünïcode name.txt", data: "ü" },
  ];
  const zip = storedZip(files);
  const entries = await readZipIndex(zip);
  assert.deepEqual(entries.map((e) => e.name), files.map((f) => f.name));
  assert.ok(entries.every((e) => e.method === 0));
  assert.equal(await text(zip, entries[0]), '{"a": 1}');
  assert.equal(await text(zip, entries[2]), "ü");
  const buffer = new Uint8Array(await zip.arrayBuffer());
  assert.deepEqual([...buffer.subarray(0, 4)], [0x50, 0x4b, 3, 4]); // the server wants a file entry first
});

for (const spec of DEMO_SCANS) {
  test(`the demo scan ${spec.key} is a complete scan bundle`, async () => {
    const zip = await demoBundle(spec, read, new Date("2026-12-09T12:00:00Z"));
    const entries = await readZipIndex(zip);
    const byName = Object.fromEntries(entries.map((e) => [e.name, e]));
    const json = async (name) => JSON.parse(await text(zip, byName[name]));

    const manifest = await json("bundle.json");
    assert.equal(entries[0].name, "bundle.json");
    assert.deepEqual({ format: manifest.format, version: manifest.version, mode: manifest.mode, status: manifest.status, name: manifest.name }, { format: "roomreset-scan", version: 1, mode: "Upload", status: "ok", name: spec.name });
    assert.match(manifest.scan_id, /^[A-Za-z0-9_-]{1,64}$/);

    const frames = entries.filter((e) => /^frames\/frame_\d{5}\.jpg$/.test(e.name));
    const status = await json("status.json");
    assert.equal(status.status, "ok");
    assert.equal(status.result.num_frames, frames.length);
    assert.ok(status.result.num_registered <= status.result.num_frames);

    const model = await json("room_model.json");
    const { points } = JSON.parse(readFileSync(join(publicDemo, spec.room, spec.which, "model.json"), "utf8"));
    assert.equal(model.points.length, points.length);
    assert.equal(status.result.num_points, points.length);

    const { cameras } = await json("cameras.json");
    for (const camera of cameras) assert.ok(byName[`photos/${camera.name}`], `photos/${camera.name}`);
    assert.equal(frames.length, cameras.length);

    const info = await json("preview/info.json");
    assert.equal(info.source, "final");
    assert.equal(info.num_points, points.length);
    assert.ok(byName["preview/points.bin"]);

    const ply = new Uint8Array(await zip.slice(byName["points.ply"].offset + 30 + "points.ply".length, byName["points.ply"].offset + 30 + "points.ply".length + byName["points.ply"].size).arrayBuffer());
    const header = new TextDecoder().decode(ply.subarray(0, 300));
    assert.match(header, /^ply\nformat binary_little_endian 1\.0\nelement vertex (\d+)\n/);
    assert.equal(Number(header.match(/element vertex (\d+)/)[1]), points.length);
    assert.equal(ply.length, header.indexOf("end_header\n") + "end_header\n".length + 15 * points.length);

    // What one click sends: printed, so a change to the demo shows its cost.
    console.log(`${spec.key}: ${(zip.size / 1e6).toFixed(1)} MB, ${frames.length} frames, ${points.length} points`);
    if (process.env.BUNDLE_PYTHON) await importWithBackend(zip, spec);
  });
}

test("point colours come from the preview, grey without one", () => {
  const preview = new Uint8Array(16 + 12 * 2 + 12 * 1 + 3 * 2);
  const view = new DataView(preview.buffer);
  view.setUint32(0, 0x3156504c, true);
  view.setUint32(8, 2, true);
  view.setUint32(12, 1, true);
  preview.set([10, 20, 30, 40, 50, 60], 16 + 24 + 12);
  assert.deepEqual([...previewColours(preview, 2)], [10, 20, 30, 40, 50, 60]);
  assert.equal(previewColours(preview, 3), null);
  const ply = pointsPly([[1, 2, 3]], null);
  assert.deepEqual([...ply.subarray(-3)], [160, 160, 160]);
  assert.equal(new DataView(ply.buffer).getFloat32(ply.length - 15, true), 1);
});

test("a demo scan counts as made before the later ones of its room, after the earlier ones", () => {
  const [before, after, other] = DEMO_SCANS;
  const now = Date.parse("2026-12-09T12:00:00Z");
  const at = (spec, listed = []) => Date.parse(demoCreatedAt(spec, listed, now));
  // All at once: in DEMO_SCANS order, a minute apart, the last one now.
  assert.ok(at(before) < at(after) && at(after) < at(other) && at(other) === now);
  // The before added again (it was deleted) while the after is listed since long ago: still before it.
  const oldAfter = { demo: after.key, createdAt: "2026-12-01T09:00:00Z" };
  assert.ok(at(before, [oldAfter]) < Date.parse(oldAfter.createdAt));
  // The after added again while the before was added just now: still after it.
  const newBefore = { demo: before.key, createdAt: new Date(now).toISOString() };
  assert.ok(at(after, [newBefore]) > now);
  // Another room's scan does not count.
  assert.equal(at(before, [{ demo: other.key, createdAt: "2026-12-01T09:00:00Z" }]), at(before));
});

// The backend's checks of an uploaded zip, on this one (BUNDLE_PYTHON set).
async function importWithBackend(zip, spec) {
  const dir = mkdtempSync(join(tmpdir(), "demo-bundle-"));
  try {
    const file = join(dir, "scan.zip");
    writeFileSync(file, Buffer.from(await zip.arrayBuffer()));
    const backend = fileURLToPath(new URL("../../backend/", import.meta.url));
    const code = `
import sys, json, pathlib
sys.path.insert(0, sys.argv[1])
from api import bundle
target = pathlib.Path(sys.argv[3]); target.mkdir()
with open(sys.argv[2], "rb") as source:
    checked = bundle.open_bundle(source)
    bundle.unpack(checked, target)
print(json.dumps({"mode": checked.mode, "status": checked.status, "name": checked.name, "frames": len(checked.frames)}))
`;
    const out = JSON.parse(execFileSync(process.env.BUNDLE_PYTHON, ["-I", "-c", code, backend, file, join(dir, "unpacked")], { encoding: "utf8" }));
    assert.deepEqual({ mode: out.mode, status: out.status, name: out.name }, { mode: "Upload", status: "ok", name: spec.name });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}
