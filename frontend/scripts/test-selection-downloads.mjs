// node --test scripts/test-selection-downloads.mjs: what "Download" in the selection bar of My
// scans fetches (api/scans.js downloadsOf): each chosen scan's own zip, a comparison's two scans
// (each its own zip), every scan once, and nothing for a built-in example or a card still
// processing. Loaded through Vite (the modules read import.meta.env).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { location: { hostname: "localhost", origin: "http://localhost:3000" } };
globalThis.addEventListener ??= () => {};

let server, scans;
before(async () => {
  server = await createServer({ root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "silent", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  scans = await server.ssrLoadModule("/src/api/scans.js");
});
after(() => server?.close());

const day = "2026-12-01T10:00:00.000Z";
const single = (id, fields = {}) => ({ id, kind: "single", name: `Scan ${id}`, createdAt: day, status: "ready", ...fields });
const pair = (id, before, after, fields = {}) => ({ id, name: "Lab", createdAt: day, status: "ready", scanIds: [before, after], ...fields });

test("each scan its own zip, named as on its page", () => {
  const { files, skipped } = scans.downloadsOf([single("a"), single("b", { demoKey: "seminar-room/before", name: "Demo · Seminar room (before)" })]);
  assert.deepEqual(files, [
    { id: "a", which: "scan", name: "Scan a 2026-12-01" },
    { id: "b", which: "scan", name: "Demo · Seminar room (before) 2026-12-01" },
  ]);
  assert.deepEqual(skipped, { examples: 0, processing: 0 });
});

test("a comparison brings its two scans, each its own zip", () => {
  const { files } = scans.downloadsOf([pair("c1", "b1", "a1")]);
  assert.deepEqual(files, [
    { id: "b1", which: "before", name: "Lab – before 2026-12-01" },
    { id: "a1", which: "after", name: "Lab – after 2026-12-01" },
  ]);
});

test("a scan in two chosen comparisons (or chosen too) downloads once", () => {
  const { files } = scans.downloadsOf([pair("c1", "s1", "s2"), pair("c2", "s1", "s3"), single("s2")]);
  assert.deepEqual(files.map((f) => f.id), ["s1", "s2", "s3"]);
});

test("built-in examples and cards still processing are left out, and counted", () => {
  const { files, skipped } = scans.downloadsOf([single("a"), { id: "ex1", name: "Example", example: true, scanIds: ["x", "y"], status: "ready" }, single("p", { status: "processing" }), pair("c", "b", "d", { status: "processing" })]);
  assert.deepEqual(files.map((f) => f.id), ["a"]);
  assert.deepEqual(skipped, { examples: 1, processing: 2 });
});

test("failed or incomplete scans still download (the server keeps their files), as on their page", () => {
  const { files } = scans.downloadsOf([single("f", { status: "failed" }), single("i", { status: "incomplete" })]);
  assert.deepEqual(files.map((f) => f.id), ["f", "i"]);
});

test("nothing chosen, nothing to download", () => {
  assert.deepEqual(scans.downloadsOf([]), { files: [], skipped: { examples: 0, processing: 0 } });
});

test("the viewer's comparison (before and after, no scanIds) has the same two zips", () => {
  assert.deepEqual(scans.scanZips({ id: "c", name: "Lab", createdAt: day, status: "ready", before: "b", after: "a" }).map((z) => [z.id, z.which]), [["b", "before"], ["a", "after"]]);
});
