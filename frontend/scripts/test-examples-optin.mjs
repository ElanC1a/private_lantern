// node --test scripts/test-examples-optin.mjs: the built-in example rooms (mocks/scans.js) are not
// in My scans until asked for ("Add demo scans", or an "Explore rooms" link: api/examples.js
// showExamples). Then they are listed, but for the ones removed one by one, which "Bring them
// back" (api/trash.js restoreExamples) lists again. Demo scans in the library count as asked for.
// Blocked storage lists none until asked for, then lists them while the page is open. The modules are loaded through Vite (they read
// import.meta.env), against a stand-in localStorage.
import assert from "node:assert/strict";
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
globalThis.addEventListener ??= () => {}; // api/trash.js listens for pagehide


let server, mods;
async function load() {
  server.moduleGraph.invalidateAll(); // a fresh page: nothing remembered in memory
  const [scans, examples, trash, mocks] = await Promise.all(["/src/api/scans.js", "/src/api/examples.js", "/src/api/trash.js", "/src/mocks/scans.js"].map((path) => server.ssrLoadModule(path)));
  return { scans, examples, trash, all: mocks.MOCK_SCANS.map((scan) => scan.id) };
}
before(async () => {
  server = await createServer({ root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "silent", server: { middlewareMode: true, hmr: false }, appType: "custom" });
});
after(() => server?.close());
const noServer = async (url) => ({ ok: false, status: 500, json: async () => ({ detail: { message: `unexpected ${url}` } }) });
beforeEach(async () => {
  globalThis.fetch = noServer;
  blocked = false;
  data.clear();
  mods = await load();
});

const listed = async () => (await mods.scans.getScans()).filter((card) => card.example).map((card) => card.id);

test("a fresh browser lists no example", async () => {
  assert.deepEqual(await listed(), []);
  assert.equal(mods.examples.examplesShown(), false);
  assert.equal(mods.examples.isExampleListed(mods.all[0]), false);
});

test("asked for, every example is listed, and stays so on the next visit", async () => {
  assert.ok(mods.all.length >= 2);
  mods.examples.showExamples();
  assert.deepEqual(await listed(), mods.all);
  mods = await load(); // the page opened again
  assert.equal(mods.examples.examplesShown(), true);
  assert.deepEqual(await listed(), mods.all);
});

test("demo scans already in the library (added before this setting) count as asked for", async () => {
  data.set("lantern.scans", JSON.stringify([{ id: "demo1", demo: "seminar-before", mode: "Upload", createdAt: new Date().toISOString(), status: "ok" }]));
  assert.equal(mods.examples.examplesShown(), true);
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => ({ id: "demo1", status: "ok", num_frames: 1, num_registered: 1, num_points: 1 }) });
  assert.deepEqual(await listed(), mods.all);
});

test("removing one example hides only that one; Bring them back lists it again", async () => {
  const [first, ...rest] = mods.all;
  mods.examples.showExamples();
  mods.examples.hideExample(first);
  assert.deepEqual(await listed(), rest);
  assert.deepEqual(mods.examples.removedExamples(), [first]);
  assert.equal(mods.examples.isExampleListed(first), false);
  assert.equal(mods.examples.isExampleListed(rest[0]), true);
  mods.trash.restoreExamples();
  assert.deepEqual(await listed(), mods.all);
  assert.deepEqual(mods.examples.removedExamples(), []);
});

test("examples removed earlier are not offered back while examples are off", async () => {
  mods.examples.hideExample(mods.all[0]);
  assert.deepEqual(mods.examples.removedExamples(), []);
  assert.deepEqual(await listed(), []);
  mods.examples.showExamples();
  assert.deepEqual(mods.examples.removedExamples(), [mods.all[0]]);
  assert.deepEqual(await listed(), mods.all.slice(1));
});

test("blocked storage: none at first, then listed while the page is open", async () => {
  blocked = true;
  assert.deepEqual(await listed(), []);
  assert.doesNotThrow(() => mods.examples.showExamples());
  assert.deepEqual(await listed(), mods.all);
  mods = await load(); // closed and opened again: nothing was remembered
  assert.deepEqual(await listed(), []);
});

test("demo scans from before the setting keep the examples on once they are deleted", async () => {
  data.set("lantern.scans", JSON.stringify([{ id: "demo1", demo: "lecture-hall/before", mode: "Upload", createdAt: new Date().toISOString(), status: "ok" }]));
  assert.equal(mods.examples.examplesShown(), true);
  data.set("lantern.scans", "[]"); // the last demo scan deleted
  assert.equal(mods.examples.examplesShown(), true, "still on");
  mods = await load(); // and on the next visit
  assert.equal(mods.examples.examplesShown(), true);
  assert.deepEqual(await listed(), mods.all);
});

test("adding demo scans and deleting them all leaves the examples on", async () => {
  mods.examples.showExamples(); // what "Add demo scans" does first
  data.set("lantern.scans", JSON.stringify([{ id: "demo1", demo: "lecture-hall/before", mode: "Upload", createdAt: new Date().toISOString(), status: "ok" }]));
  data.set("lantern.scans", "[]");
  mods = await load();
  assert.deepEqual(await listed(), mods.all);
});

test("Bring them back lists an example removed while its own delete still waited", async () => {
  const [first] = mods.all;
  mods.examples.showExamples();
  mods.trash.trash({ id: first, name: "Example", example: true, kind: "compare" });
  assert.ok(mods.trash.isHidden(first));
  mods.trash.restoreExamples();
  assert.ok(!mods.trash.isHidden(first), "listed again at once");
  assert.deepEqual(mods.trash.getEntries(), [], "its delete is not waiting any more");
  assert.deepEqual(await listed(), mods.all);
});
