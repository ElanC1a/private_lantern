// node --test scripts/test-compared-scans.mjs: two scans that are compared move into their
// comparison: they leave the Scans tab of My scans, but stay in the library (api/scans.js getScans
// comparedIn, isListed). They come back when the comparison fails or is removed, and a demo scan
// moved into a comparison still counts as there ("Add demo scans" adds it again only once it is
// really gone). The modules are loaded through Vite (they read import.meta.env), against a
// stand-in localStorage and a stand-in API.
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const data = new Map();
globalThis.localStorage = {
  getItem: (key) => (data.has(key) ? data.get(key) : null),
  setItem: (key, value) => data.set(key, String(value)),
  removeItem: (key) => data.delete(key),
};
globalThis.window = { location: { hostname: "localhost", origin: "http://localhost:3000" } };
globalThis.addEventListener ??= () => {}; // api/trash.js listens for pagehide

// The API: every scan is done; each comparison has the status in `comparisons` (by id).
const comparisons = new Map();
let nextComparison = 1;
globalThis.fetch = async (url, { method = "GET", body } = {}) => {
  const { pathname: path, searchParams: query } = new URL(url);
  const answer = (json, status = 200) => ({ ok: status < 400, status, json: async () => json });
  let m;
  if (method === "GET" && (m = path.match(/^\/api\/scans\/([^/]+)$/))) return answer({ id: m[1], status: "ok", num_frames: 100, num_registered: 90, num_points: 1000 });
  if (method === "GET" && path === "/api/comparisons") {
    // As the server: only the comparisons of one pair, or of one scan, never all of them.
    const [b, a, scan] = ["before", "after", "scan"].map((key) => query.get(key));
    if (b && a && !scan) return answer([...comparisons.values()].filter((c) => c.before === b && c.after === a).reverse());
    if (scan && !b && !a) return answer([...comparisons.values()].filter((c) => c.before === scan || c.after === scan).reverse());
    return answer({ detail: { code: "filter_required", message: "filter required" } }, 400);
  }
  if (method === "POST" && path === "/api/comparisons") {
    const { before: b, after: a } = JSON.parse(body);
    const c = { id: `cmp${nextComparison++}`, before: b, after: a, status: "processing" };
    comparisons.set(c.id, c);
    return answer(c);
  }
  if (method === "GET" && (m = path.match(/^\/api\/comparisons\/([^/]+)$/))) {
    const c = comparisons.get(m[1]);
    return c ? answer({ ...c, changes: [], error: c.status === "failed" ? { message: "Not enough shared structure." } : null }) : answer({ detail: { message: "not found" } }, 404);
  }
  return answer({ detail: { message: `unexpected ${method} ${path}` } }, 500);
};

let server, scans, lib, demo, trash;
before(async () => {
  server = await createServer({ root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "silent", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  scans = await server.ssrLoadModule("/src/api/scans.js");
  lib = await server.ssrLoadModule("/src/api/library.js");
  demo = await server.ssrLoadModule("/src/api/demoScans.js");
  trash = await server.ssrLoadModule("/src/api/trash.js");
});
after(() => server?.close());

const at = (hours) => new Date(Date.UTC(2026, 11, 1, hours)).toISOString();
beforeEach(() => {
  data.clear();
  comparisons.clear();
  data.set(
    "lantern.scans",
    JSON.stringify([
      { id: "s1", mode: "Live", createdAt: at(1), defaultName: "Live scan 1", status: "ok" },
      { id: "s2", mode: "Live", createdAt: at(2), defaultName: "Live scan 2", status: "ok" },
      { id: "s3", mode: "AR", createdAt: at(3), defaultName: "AR scan 3", status: "ok" },
    ]),
  );
});

// The ids My scans lists on its Scans tab, and those still in My scans (moved into a comparison too).
async function tab() {
  const cards = (await scans.getScans()).filter((card) => card.kind === "single");
  return { listed: cards.filter(scans.isListed).map((c) => c.id).sort(), kept: cards.filter(scans.isKept).map((c) => c.id).sort(), cards };
}

test("before any comparison every scan is listed", async () => {
  assert.deepEqual((await tab()).listed, ["s1", "s2", "s3"]);
});

test("comparing two scans moves both into the comparison; the library keeps them", async () => {
  const pair = await lib.comparePair("Lab", "s1", "s2");
  const { listed, kept, cards } = await tab();
  assert.deepEqual(listed, ["s3"]);
  assert.deepEqual(kept, ["s1", "s2", "s3"]);
  assert.deepEqual(cards.find((c) => c.id === "s1").comparedIn, [pair.id]);
  assert.deepEqual(lib.loadScans().map((s) => s.id).sort(), ["s1", "s2", "s3"]); // nothing forgotten
  comparisons.get(pair.id).status = "ok";
  assert.deepEqual((await tab()).listed, ["s3"], "a finished comparison holds them too");
});

test("a failed comparison gives its scans back", async () => {
  const pair = await lib.comparePair("Lab", "s1", "s2");
  comparisons.get(pair.id).status = "failed";
  const { listed, cards } = await tab();
  assert.deepEqual(listed, ["s1", "s2", "s3"]);
  assert.deepEqual(cards.find((c) => c.id === "s2").comparedIn, []);
});

test("removing the comparison gives its scans back; while it waits for Undo they show already", async () => {
  const pair = await lib.comparePair("Lab", "s1", "s2");
  const pairCard = (await scans.getScans()).find((c) => c.id === pair.id);
  trash.trash(pairCard); // "Remove" pressed: the comparison waits for Undo, its scans show again
  assert.deepEqual((await tab()).listed, ["s1", "s2", "s3"]);
  trash.undo(trash.getEntries()[0]); // Undo: they go back into it
  assert.deepEqual((await tab()).listed, ["s3"]);
  lib.removePair(pair.id); // removed for good (what the wait ends with)
  assert.deepEqual((await tab()).listed, ["s1", "s2", "s3"]);
});

test("a scan in two comparisons stays out while either is not failed", async () => {
  const first = await lib.comparePair("A", "s1", "s2");
  const second = await lib.comparePair("B", "s1", "s3");
  assert.deepEqual((await tab()).listed, []);
  comparisons.get(first.id).status = "failed";
  assert.deepEqual((await tab()).listed, ["s2"], "s1 is still in the second comparison");
  comparisons.get(second.id).status = "failed";
  assert.deepEqual((await tab()).listed, ["s1", "s2", "s3"]);
});

test("a comparison still waiting for its scans (pending id) holds them as well", async () => {
  const scansStatus = globalThis.fetch;
  globalThis.fetch = async (url, init) => (/\/api\/scans\/s2$/.test(new URL(url).pathname) ? { ok: true, status: 200, json: async () => ({ id: "s2", status: "processing", num_frames: 1, num_registered: 0, num_points: 0 }) } : scansStatus(url, init));
  try {
    await lib.comparePair("Lab", "s1", "s2");
    assert.deepEqual((await tab()).listed, ["s3"]);
  } finally {
    globalThis.fetch = scansStatus;
  }
});

test("a demo scan moved into a comparison still counts as there: Add demo scans does not add it again", async () => {
  const [spec] = demo.DEMO_SCANS;
  data.set("lantern.scans", JSON.stringify([...JSON.parse(data.get("lantern.scans")), { id: "d1", mode: "Upload", createdAt: at(4), defaultName: spec.name, demo: spec.key, status: "ok" }]));
  await lib.comparePair("Demo", "d1", "s3");
  const cards = await scans.getScans();
  assert.equal(cards.find((c) => c.id === "d1").demoKey, spec.key);
  assert.ok(!cards.filter(scans.isListed).some((c) => c.id === "d1"), "not listed");
  const missing = demo.missingDemoScans(cards.filter(scans.isKept)).map((s) => s.key);
  assert.ok(!missing.includes(spec.key), "not missing");
  assert.equal(missing.length, demo.DEMO_SCANS.length - 1);
});

test("comparing a pair again replaces its failed comparison: one entry, old links still find it", async () => {
  const first = await lib.comparePair("Lab", "s1", "s2");
  comparisons.get(first.id).status = "failed";
  const second = await lib.comparePair("Lab", "s1", "s2");
  assert.notEqual(second.id, first.id, "a new comparison on the server");
  const pairs = lib.loadPairs();
  assert.equal(pairs.length, 1);
  assert.equal(pairs[0].id, second.id);
  assert.equal(lib.findPair(first.id)?.id, second.id, "the failed one's link");
  assert.deepEqual((await tab()).listed, ["s3"]);
});

test("comparing a pair that is being compared keeps one entry", async () => {
  const first = await lib.comparePair("Lab", "s1", "s2");
  const second = await lib.comparePair("Lab", "s1", "s2");
  assert.equal(second.id, first.id, "the same comparison on the server");
  assert.equal(lib.loadPairs().length, 1);
});
