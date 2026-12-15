// The custom order of My scans (the "Custom order" sort, pages/ScanList.jsx): the ids of one tab's
// entries in the order the person put them, by dragging a card, Alt+↑/↓ or Move up/down in the
// selection bar. Kept per tab in this browser (localStorage, never throwing: storage.js).
//
//   - Entries the order does not know (new scans, or any made after it was last saved) come first,
//     newest first, so a new scan shows at the top.
//   - Ids that are no longer listed (deleted) are ignored, and dropped when the order is saved.
//   - It holds every entry of the tab, not only those a search shows: moving one of the shown
//     entries keeps the others where they were.
// No imports but storage.js, so scripts/test-custom-order.mjs runs it in node.
import { readSetting, writeSetting } from "./storage.js";

const KEY = (tab) => `roomreset.order.${tab}`;

// The saved order of `tab` ("scans" | "comparisons"), or null when there is none.
export function loadOrder(tab) {
  try {
    const order = JSON.parse(readSetting(KEY(tab)));
    return Array.isArray(order) && order.every((id) => typeof id === "string") ? order : null;
  } catch {
    return null;
  }
}

export function saveOrder(tab, order) {
  writeSetting(KEY(tab), JSON.stringify(order));
}

const newestFirst = (a, b) => new Date(b.createdAt) - new Date(a.createdAt);

// A comparator for Array.sort() that puts entries ({ id, createdAt }) in `order`: unknown ones
// first, newest first, then the known ones in their order.
export function byOrder(order) {
  const rank = new Map((order ?? []).map((id, i) => [id, i]));
  return (a, b) => {
    const ra = rank.get(a.id) ?? -1;
    const rb = rank.get(b.id) ?? -1;
    if (ra === -1 && rb === -1) return newestFirst(a, b);
    return ra - rb;
  };
}

// The order as it is shown now: the ids of `entries` (every entry of the tab) sorted by `compare`.
// What the custom order starts from when the person first moves something.
export const seedOrder = (entries, compare) => [...entries].sort(compare).map((entry) => entry.id);

// `order` brought up to date with the tab's `entries`: unknown ones put first (newest first), gone
// ones dropped. The result holds each listed id once.
export function currentOrder(order, entries) {
  const ids = new Set(entries.map((entry) => entry.id));
  const kept = (order ?? []).filter((id, i, all) => ids.has(id) && all.indexOf(id) === i);
  const known = new Set(kept);
  const fresh = entries.filter((entry) => !known.has(entry.id)).sort(newestFirst).map((entry) => entry.id);
  return [...fresh, ...kept];
}

// `order` with `id` taken out and put just before or after `targetId` ("before" | "after"). The
// same order when either is not in it, or the two are the same.
export function moveTo(order, id, targetId, place) {
  if (id === targetId || !order.includes(id) || !order.includes(targetId)) return order;
  const rest = order.filter((other) => other !== id);
  const at = rest.indexOf(targetId) + (place === "after" ? 1 : 0);
  return [...rest.slice(0, at), id, ...rest.slice(at)];
}

// `order` with `id` moved one place up (-1) or down (+1) among `shown` (the ids shown, in their
// order: a search may leave out some): just before the shown entry above it, or just after the
// one below. Returns { order, index } (its new place among `shown`, from 0), or null at an end.
export function moveBy(order, id, step, shown) {
  const i = shown.indexOf(id);
  const j = i + step;
  if (i === -1 || j < 0 || j >= shown.length) return null;
  return { order: moveTo(order, id, shown[j], step < 0 ? "before" : "after"), index: j };
}
