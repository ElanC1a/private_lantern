// node --test scripts/test-custom-order.mjs: My scans' custom order (utils/customOrder.js): seeded
// from the order shown, moved, kept up to date as scans come and go, saved per tab, and given back
// when "Custom order" is chosen again after another sort.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

const data = new Map();
globalThis.localStorage = {
  blocked: false,
  getItem(key) {
    if (this.blocked) throw new Error("SecurityError");
    return data.has(key) ? data.get(key) : null;
  },
  setItem(key, value) {
    if (this.blocked) throw new Error("SecurityError");
    data.set(key, String(value));
  },
};
const { byOrder, currentOrder, loadOrder, moveBy, moveTo, saveOrder, seedOrder } = await import("../src/utils/customOrder.js");

beforeEach(() => {
  data.clear();
  localStorage.blocked = false;
});

const entry = (id, day) => ({ id, createdAt: `2026-12-0${day}T10:00:00Z` });
const entries = [entry("a", 1), entry("b", 2), entry("c", 3), entry("d", 4)];
const newest = (x, y) => new Date(y.createdAt) - new Date(x.createdAt);
const oldest = (x, y) => -newest(x, y);
const ids = (list) => list.map((e) => e.id);

test("seeded from the order shown", () => {
  assert.deepEqual(seedOrder(entries, newest), ["d", "c", "b", "a"]);
  assert.deepEqual(seedOrder(entries, oldest), ["a", "b", "c", "d"]);
});

test("a move puts the entry before or after the target", () => {
  const order = ["d", "c", "b", "a"];
  assert.deepEqual(moveTo(order, "a", "d", "before"), ["a", "d", "c", "b"]);
  assert.deepEqual(moveTo(order, "d", "a", "after"), ["c", "b", "a", "d"]);
  assert.deepEqual(moveTo(order, "c", "b", "after"), ["d", "b", "c", "a"]);
  assert.equal(moveTo(order, "c", "c", "after"), order);
  assert.equal(moveTo(order, "x", "c", "after"), order);
});

test("moving up and down among the shown entries skips the hidden ones", () => {
  const order = ["d", "c", "b", "a"];
  // A search shows only d, b and a: b up goes before d, past the hidden c.
  assert.deepEqual(moveBy(order, "b", -1, ["d", "b", "a"]), { order: ["b", "d", "c", "a"], index: 0 });
  assert.deepEqual(moveBy(order, "d", 1, ["d", "b", "a"]), { order: ["c", "b", "d", "a"], index: 1 });
  assert.equal(moveBy(order, "d", -1, ["d", "b", "a"]), null);
  assert.equal(moveBy(order, "a", 1, ["d", "b", "a"]), null);
});

test("new entries come first, newest first; deleted ones drop out", () => {
  const order = ["b", "a", "gone"];
  assert.deepEqual(currentOrder(order, entries), ["d", "c", "b", "a"]);
  const sorted = [...entries, entry("e", 5)].sort(byOrder(["b", "a"]));
  assert.deepEqual(ids(sorted), ["e", "d", "c", "b", "a"]);
  assert.deepEqual(currentOrder(["a", "a", "b"], entries.slice(0, 2)), ["a", "b"]);
});

test("saved per tab, and back after switching to another sort", () => {
  const custom = moveTo(seedOrder(entries, newest), "a", "d", "before");
  saveOrder("scans", custom);
  assert.deepEqual(loadOrder("scans"), ["a", "d", "c", "b"]);
  assert.equal(loadOrder("comparisons"), null);
  // Oldest first for a while: the custom order stays saved, and sorts the same when chosen again.
  assert.deepEqual(ids([...entries].sort(oldest)), ["a", "b", "c", "d"]);
  assert.deepEqual(ids([...entries].sort(byOrder(loadOrder("scans")))), ["a", "d", "c", "b"]);
});

test("blocked or broken storage: no order, and no throw", () => {
  data.set("roomreset.order.scans", "{not json");
  assert.equal(loadOrder("scans"), null);
  data.set("roomreset.order.scans", JSON.stringify([1, 2]));
  assert.equal(loadOrder("scans"), null);
  localStorage.blocked = true;
  assert.doesNotThrow(() => saveOrder("scans", ["a"]));
  assert.equal(loadOrder("scans"), null);
});

test("scans that leave for a comparison and come back keep their slots; a demo scan added again comes first", () => {
  const order = ["c", "a", "d", "b"];
  // a and d are compared: My scans keeps them in the order (keptInTab), only not shown
  const shown = entries.filter((e) => !["a", "d"].includes(e.id));
  assert.deepEqual(ids([...shown].sort(byOrder(currentOrder(order, entries)))), ["c", "b"]);
  // the comparison is removed: both are shown again where they were
  assert.deepEqual(ids([...entries].sort(byOrder(currentOrder(order, entries)))), ["c", "a", "d", "b"]);
  // b (a demo scan) deleted, then added again: a new id, first in the order
  const again = [...entries.filter((e) => e.id !== "b"), entry("b2", 5)];
  assert.deepEqual(currentOrder(order, again), ["b2", "c", "a", "d"]);
});
