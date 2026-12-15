// node --test scripts/test-demo-scans.mjs: "Add demo scans" (api/demoScans.js addDemoScans) adds
// each demo scan once, however it is asked: twice in one page, from two tabs at once (two copies
// of the modules sharing one localStorage and the Web Locks of navigator.locks, as two tabs do),
// after an upload failed half way (Retry adds the rest, no half entries), after a demo scan was
// deleted on the server, and while a deleted one still waits for Undo (its delete is finished
// first, so Undo cannot bring back a second copy). The modules are loaded through Vite (they read
// import.meta.env), against a stand-in localStorage, fetch and XMLHttpRequest (the zip goes up in
// parts, api/partUpload.js), with the demo files from public/demo/.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const data = new Map();
let blocked = false;
const guard = (fn) => (...args) => {
  if (blocked) throw new DOMException("The operation is insecure.", "SecurityError");
  return fn(...args);
};
globalThis.localStorage = {
  getItem: guard((key) => (data.has(key) ? data.get(key) : null)),
  setItem: guard((key, value) => data.set(key, String(value))),
  removeItem: guard((key) => data.delete(key)),
};
globalThis.window = { location: { hostname: "localhost", origin: "http://localhost:3000" } };
globalThis.addEventListener ??= () => {};

// ---------- the API ----------
const publicDir = fileURLToPath(new URL("../public/", import.meta.url));
const server = { scans: new Map(), uploads: new Map(), n: 0, finishes: 0, failFinish: new Set(), finishDelay: 0, deleted: [] };
const answer = (json, status = 200) => ({ ok: status < 400, status, headers: new Headers(), json: async () => json, arrayBuffer: async () => new ArrayBuffer(0) });
globalThis.fetch = async (url, { method = "GET" } = {}) => {
  const path = url.startsWith("/") ? url : new URL(url).pathname;
  if (path.startsWith("/demo/")) {
    const bytes = readFileSync(publicDir + path.slice(1));
    return { ok: true, status: 200, arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) };
  }
  const m = path.match(/^\/api\/scans\/([^/]+)$/);
  if (m && method === "GET") return server.scans.has(m[1]) ? answer(server.scans.get(m[1])) : answer({ detail: { message: "not found" } }, 404);
  if (m && method === "DELETE") {
    if (!server.scans.delete(m[1])) return answer({ detail: { message: "not found" } }, 404);
    server.deleted.push(m[1]);
    return answer(null, 204);
  }
  return answer({ detail: { message: `unexpected ${method} ${path}` } }, 500);
};
class FakeXhr {
  upload = {};
  open(method, url) {
    Object.assign(this, { method, url: new URL(url) });
  }
  setRequestHeader() {}
  abort() {}
  async send(body) {
    const { method, url } = this;
    const reply = (status, response) => setTimeout(() => Object.assign(this, { status, response }).onload());
    let m;
    if (method === "POST" && url.pathname === "/api/scans/bundle/uploads") {
      const id = `u${++server.n}`;
      server.uploads.set(id, { head: "" });
      return reply(201, { id });
    }
    if (method === "PUT" && (m = url.pathname.match(/uploads\/([^/]+)$/))) {
      const up = server.uploads.get(m[1]);
      const bytes = new Uint8Array(await body.arrayBuffer());
      const offset = Number(url.searchParams.get("offset"));
      if (offset === 0) up.head = Buffer.from(bytes.subarray(0, 4096)).toString("latin1");
      return reply(200, { received: offset + bytes.length });
    }
    if (method === "POST" && (m = url.pathname.match(/uploads\/([^/]+)\/finish$/))) {
      const up = server.uploads.get(m[1]);
      server.uploads.delete(m[1]);
      const ordinal = ++server.finishes;
      if (server.finishDelay) await new Promise((r) => setTimeout(r, server.finishDelay));
      if (server.failFinish.has(ordinal)) return reply(500, { detail: { code: "server_error", message: "Could not unpack." } });
      const source = up.head.match(/"scan_id":\s*"([^"]+)"/)[1];
      const scan = { id: `s${++server.n}`, status: "ok", mode: "Upload", num_frames: 1, num_registered: 1, num_points: 10, source };
      server.scans.set(scan.id, scan);
      return reply(201, scan);
    }
    if (method === "DELETE") {
      server.uploads.delete(url.pathname.split("/").pop());
      return reply(204, null);
    }
    reply(500, { detail: { message: `unexpected ${method} ${url.pathname}` } });
  }
}
globalThis.XMLHttpRequest = FakeXhr;

let vite;
// A tab: its own copy of the modules (nothing shared but localStorage and navigator.locks).
async function openTab() {
  vite.moduleGraph.invalidateAll();
  const [demo, lib, trash] = await Promise.all(["/src/api/demoScans.js", "/src/api/library.js", "/src/api/trash.js"].map((p) => vite.ssrLoadModule(p)));
  return { demo, lib, trash };
}
before(async () => {
  vite = await createServer({ root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "silent", server: { middlewareMode: true, hmr: false }, appType: "custom" });
});
after(() => vite?.close());
beforeEach(() => {
  data.clear();
  blocked = false;
  server.scans.clear();
  server.uploads.clear();
  Object.assign(server, { finishes: 0, finishDelay: 0, deleted: [] });
  server.failFinish.clear();
});

const keys = (lib) => lib.demoEntries().map((e) => e.demo).sort();
const ALL = ["lecture-hall/before", "seminar-room/after", "seminar-room/before"];

test("adds the three demo scans, and asked again adds none", async () => {
  const { demo, lib } = await openTab();
  assert.equal((await demo.addDemoScans()).length, 3);
  assert.deepEqual(keys(lib), ALL);
  assert.deepEqual(await demo.addDemoScans(), []);
  assert.equal(server.scans.size, 3);
});

test("asked twice in one page while it runs: one run", async () => {
  const { demo, lib } = await openTab();
  const [a, b] = await Promise.all([demo.addDemoScans(), demo.addDemoScans()]);
  assert.equal(a, b);
  assert.equal(server.scans.size, 3);
  assert.equal(lib.demoEntries().length, 3);
});

test("two tabs at once: each demo scan once, on the server and in the library", async () => {
  server.finishDelay = 20;
  const one = await openTab();
  const two = await openTab();
  assert.notEqual(one.demo.addDemoScans, two.demo.addDemoScans, "two copies of the module");
  const [a, b] = await Promise.all([one.demo.addDemoScans(), two.demo.addDemoScans()]);
  assert.equal(a.length + b.length, 3);
  assert.equal(server.scans.size, 3);
  assert.deepEqual(keys(one.lib), ALL);
});

test("an upload that fails half way: the ones before it are in, no half entry, Retry adds the rest", async () => {
  server.failFinish.add(2);
  const { demo, lib } = await openTab();
  await assert.rejects(demo.addDemoScans(), /Could not unpack/);
  assert.equal(lib.demoEntries().length, 1);
  assert.equal(server.scans.size, 1);
  assert.equal(server.uploads.size, 0, "no upload left open");
  assert.equal((await demo.addDemoScans()).length, 2);
  assert.deepEqual(keys(lib), ALL);
  assert.equal(server.scans.size, 3);
});

test("a demo scan the server no longer has is forgotten and added again", async () => {
  const { demo, lib } = await openTab();
  await demo.addDemoScans();
  const gone = lib.demoEntries().find((e) => e.demo === "lecture-hall/before");
  server.scans.delete(gone.id);
  const added = await demo.addDemoScans();
  assert.deepEqual(added.map((e) => e.demo), ["lecture-hall/before"]);
  assert.deepEqual(keys(lib), ALL);
  assert.ok(!lib.findScan(gone.id));
});

test("added again while a deleted one waits for Undo: that delete is finished first, Undo brings no second copy", async () => {
  const { demo, lib, trash } = await openTab();
  await demo.addDemoScans();
  const old = lib.demoEntries().find((e) => e.demo === "lecture-hall/before");
  const other = lib.demoEntries().find((e) => e.demo === "seminar-room/before");
  trash.trashMany([{ id: old.id, kind: "single", name: "Lecture hall" }, { id: other.id, kind: "single", name: "Seminar" }]);
  assert.ok(trash.isHidden(old.id));
  const added = await demo.addDemoScans();
  assert.deepEqual(added.map((e) => e.demo).sort(), ["lecture-hall/before", "seminar-room/before"]);
  assert.ok(server.deleted.includes(old.id) && server.deleted.includes(other.id), "the old ones deleted on the server");
  assert.deepEqual(trash.getEntries(), [], "nothing left to undo");
  assert.deepEqual(keys(lib), ALL, "each once");
});

test("added again while another scan of the same Undo bar waits: only the demo scan's delete is finished", async () => {
  const { demo, lib, trash } = await openTab();
  await demo.addDemoScans();
  const old = lib.demoEntries().find((e) => e.demo === "lecture-hall/before");
  data.set("lantern.scans", JSON.stringify([...JSON.parse(data.get("lantern.scans")), { id: "mine", mode: "Live", createdAt: new Date().toISOString(), defaultName: "Office", status: "ok" }]));
  server.scans.set("mine", { id: "mine", status: "ok" });
  trash.trashMany([{ id: old.id, kind: "single", name: "Lecture hall" }, { id: "mine", kind: "single", name: "Office" }]);
  await demo.addDemoScans();
  const [entry] = trash.getEntries();
  assert.deepEqual(entry.hiddenIds, ["mine"], "Office still waits, and can be undone");
  assert.equal(entry.state, "waiting");
  trash.undo(entry);
  assert.ok(lib.findScan("mine") && server.scans.has("mine"));
  assert.deepEqual(keys(lib), ALL);
});

test("storage blocked: added for this page all the same", async () => {
  blocked = true;
  const { demo, lib } = await openTab();
  assert.equal((await demo.addDemoScans()).length, 3);
  assert.deepEqual(keys(lib), ALL);
  assert.deepEqual(await demo.addDemoScans(), []);
});
