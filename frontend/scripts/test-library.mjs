// node --test scripts/test-library.mjs: a scan is in My scans from the moment the server created
// it (api/library.js addScan), under a default name, once, and the page knows when this browser
// could not store it. library.js is loaded through Vite (it reads import.meta.env), against a
// stand-in localStorage that can be blocked.
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

// A localStorage in memory. `blocked`: every read and write throws, as with cookies blocked;
// `full`: writes throw (quota), reads work.
const storage = {
  data: new Map(),
  blocked: false,
  full: false,
  getItem(key) {
    if (this.blocked) throw new Error("SecurityError");
    return this.data.has(key) ? this.data.get(key) : null;
  },
  setItem(key, value) {
    if (this.blocked || this.full) throw new Error("QuotaExceededError");
    this.data.set(key, String(value));
  },
  removeItem(key) {
    this.data.delete(key);
  },
};
globalThis.localStorage = storage;
globalThis.window = { location: { hostname: "localhost", origin: "http://localhost:3000" } };

let server;
let lib;
before(async () => {
  server = await createServer({ root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "silent", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  lib = await server.ssrLoadModule("/src/api/library.js");
});
after(() => server?.close());
beforeEach(() => {
  storage.data.clear();
  storage.blocked = storage.full = false;
});

const created = (id) => ({ id, status: "collecting", num_points: 0 });
const stored = () => JSON.parse(storage.data.get("lantern.scans") ?? "[]");

test("default names: mode and time in the given locale and time zone, a video by its file name", () => {
  const at = new Date("2026-12-08T13:32:00Z"); // 14:32 in Zurich
  assert.equal(lib.defaultScanName({ mode: "AR" }, at, { locale: "en-GB", timeZone: "Europe/Zurich" }), "AR scan · 8 Dec, 14:32");
  assert.equal(lib.defaultScanName({ mode: "Live" }, at, { locale: "en-GB", timeZone: "Europe/Zurich" }), "Live scan · 8 Dec, 14:32");
  assert.match(lib.defaultScanName({ mode: "Live" }, at, { locale: "en-US", timeZone: "America/New_York" }), /^Live scan · Dec 8, 8:32\s?AM$/);
  assert.equal(lib.defaultScanName({ mode: "Upload", fileName: "IMG_1234.MOV" }, at), "Video · IMG_1234");
  assert.equal(lib.defaultScanName({ mode: null }, at, { locale: "en-GB", timeZone: "UTC" }), "Scan · 8 Dec, 13:32");
  assert.ok(lib.defaultScanName({ mode: "Upload", fileName: `${"x".repeat(200)}.mp4` }).length <= 80);
});

test("unique names: ' (2)', ' (3)' for a name already taken, ignoring case, within 80 characters", () => {
  assert.equal(lib.uniqueName("Lab", []), "Lab");
  assert.equal(lib.uniqueName("Lab", ["lab"]), "Lab (2)");
  assert.equal(lib.uniqueName("Lab", ["Lab", "Lab (2)"]), "Lab (3)");
  const long = "y".repeat(80);
  assert.equal(lib.uniqueName(long, [long]).length, 80);
  assert.ok(lib.uniqueName(long, [long]).endsWith(" (2)"));
});

test("addScan stores the scan at once, with a default name, collecting and active", () => {
  const { entry, stored: ok } = lib.addScan(created("a1"), { mode: "AR" });
  assert.equal(ok, true);
  assert.equal(stored().length, 1);
  assert.equal(entry.id, "a1");
  assert.equal(entry.status, "collecting");
  assert.match(lib.scanName(entry), /^AR scan · /);
  assert.equal(entry.name, undefined); // the person has not named it
  assert.ok(entry.activeAt);
  assert.equal(lib.isSaved("a1"), true);
  assert.equal(lib.isStored("a1"), true);
});

test("addScan is idempotent: a retry or re-render adds nothing and renames nothing", () => {
  lib.addScan(created("a1"), { mode: "Live" });
  lib.renameScan("a1", "Kitchen");
  const again = lib.addScan(created("a1"), { mode: "Live" });
  assert.equal(stored().length, 1);
  assert.equal(lib.scanName(again.entry), "Kitchen");
});

test("the same default name twice gets ' (2)'; a typed name is used and kept unique too", () => {
  const one = lib.addScan(created("u1"), { mode: "Upload", fileName: "room.mp4" }).entry;
  const two = lib.addScan(created("u2"), { mode: "Upload", fileName: "room.mp4" }).entry;
  assert.equal(lib.scanName(one), "Video · room");
  assert.equal(lib.scanName(two), "Video · room (2)");
  const typed = lib.addScan(created("u3"), { mode: "Upload", name: "  Seminar room ", fileName: "room.mp4" }).entry;
  assert.equal(lib.scanName(typed), "Seminar room");
  const again = lib.addScan(created("u4"), { mode: "Upload", name: "seminar ROOM" }).entry;
  assert.equal(lib.scanName(again), "seminar ROOM (2)");
});

test("rename, and an empty name brings the default back", () => {
  const { entry } = lib.addScan(created("a1"), { mode: "AR" });
  assert.equal(lib.scanName(lib.renameScan("a1", "Office")), "Office");
  assert.equal(lib.scanName(lib.renameScan("a1", "   ")), entry.defaultName);
  assert.equal(lib.renameScan("nope", "x"), null);
});

test("blocked storage: the entry lasts for the page, and the page is told", () => {
  storage.blocked = true;
  const { entry, stored: ok } = lib.addScan(created("b1"), { mode: "Live" });
  assert.equal(ok, false);
  assert.equal(lib.isSaved("b1"), true); // listed while the page is open
  assert.equal(lib.isStored("b1"), false);
  assert.equal(lib.scanName(lib.renameScan("b1", "Hall")), "Hall");
  assert.equal(lib.findScan("b1").name, "Hall");
  assert.equal(lib.addScan(created("b1"), { mode: "Live" }).entry.id, entry.id); // still idempotent
  assert.equal(lib.loadScans().filter((s) => s.id === "b1").length, 1);
  // Storage works again: the next write stores it, and it is no longer only the page's.
  storage.blocked = false;
  lib.renameScan("b1", "Hall 2");
  assert.equal(lib.isStored("b1"), true);
  assert.equal(stored()[0].name, "Hall 2");
  assert.equal(lib.loadScans().length, 1);
});

test("full storage: an update that cannot be written wins over the stored copy for this page", () => {
  lib.addScan(created("f1"), { mode: "AR" });
  storage.full = true;
  lib.renameScan("f1", "Attic");
  assert.equal(lib.findScan("f1").name, "Attic");
  assert.equal(lib.loadScans().length, 1);
  storage.full = false;
  lib.renameScan("f1", "Attic"); // stored now: the page's copy goes
  assert.equal(stored()[0].name, "Attic");
  assert.equal(lib.isStored("f1"), true);
});

test("corrupt storage is read as an empty library", () => {
  storage.data.set("lantern.scans", "{not json");
  assert.deepEqual(lib.loadScans(), []);
  storage.data.set("lantern.scans", '{"a":1}');
  assert.deepEqual(lib.loadScans(), []);
  assert.equal(lib.addScan(created("c1"), { mode: "AR" }).stored, true);
});

test("touchScan marks the recording as active, at most every few seconds", () => {
  lib.addScan(created("t1"), { mode: "AR" });
  const first = lib.findScan("t1").activeAt;
  lib.touchScan("t1"); // first touch of this id: written
  const second = lib.findScan("t1").activeAt;
  assert.ok(second >= first);
  storage.full = true; // a second touch right away must not even try to write
  lib.touchScan("t1");
  assert.equal(lib.findScan("t1").activeAt, second);
  lib.touchScan("unknown"); // not listed: nothing happens
  assert.equal(lib.findScan("unknown"), null);
});

// "Compare" on My scans' selection bar (pairOfChosen): exactly two of your own scans with a model
// (made or being made), the older one before; anything else gives the reason the bar shows.
test("comparing two ticked scans: the older one before, else why not", () => {
  const card = (id, createdAt, fields = {}) => ({ id, kind: "single", name: `Scan ${id}`, createdAt, ...fields });
  const older = card("a", "2026-12-08T10:00:00Z");
  const newer = card("b", "2026-12-08T12:00:00Z");
  const comparable = ["a", "b", "p"];
  assert.deepEqual(lib.pairOfChosen([newer, older], comparable), { before: "a", after: "b", name: "Comparison" });
  assert.deepEqual(lib.pairOfChosen([older, newer], comparable), { before: "a", after: "b", name: "Comparison" });
  // Named alike: the comparison takes the name.
  assert.equal(lib.pairOfChosen([{ ...older, name: "Lab" }, { ...newer, name: "Lab" }], comparable).name, "Lab");
  // A scan still processing is comparable (the comparison waits for it), as in the picker.
  assert.ok(lib.pairOfChosen([older, card("p", "2026-12-08T13:00:00Z", { status: "processing" })], comparable).before);

  assert.match(lib.pairOfChosen([], comparable).reason, /two scans/);
  assert.match(lib.pairOfChosen([older], comparable).reason, /one more/);
  assert.match(lib.pairOfChosen([older, newer, card("p", "2026-12-08T13:00:00Z")], comparable).reason, /only two/);
  assert.match(lib.pairOfChosen([older, { id: "c", kind: "compare", name: "Lab", createdAt: older.createdAt }], comparable).reason, /Comparisons/);
  assert.match(lib.pairOfChosen([older, { id: "ex", name: "Kitchen", createdAt: older.createdAt, example: true }], comparable).reason, /Example rooms/);
  assert.equal(lib.pairOfChosen([older, card("f", "2026-12-08T13:00:00Z", { name: "Broken" })], comparable).reason, "“Broken” has no 3D model to compare.");
});

test("comparing two ticked scans: by default the ones the picker offers (ok or processing in this browser)", () => {
  const entry = (id, status, createdAt) => ({ id, status, createdAt, mode: "Live", defaultName: `Live scan ${id}` });
  storage.data.set("lantern.scans", JSON.stringify([entry("a", "ok", "2026-12-08T10:00:00Z"), entry("b", "processing", "2026-12-08T11:00:00Z"), entry("f", "failed", "2026-12-08T12:00:00Z")]));
  const card = (id, createdAt) => ({ id, kind: "single", name: id, createdAt });
  assert.deepEqual(lib.pairOfChosen([card("b", "2026-12-08T11:00:00Z"), card("a", "2026-12-08T10:00:00Z")]), { before: "a", after: "b", name: "Comparison" });
  assert.match(lib.pairOfChosen([card("a", "2026-12-08T10:00:00Z"), card("f", "2026-12-08T12:00:00Z")]).reason, /no 3D model/);
});
