// Deleting with a few seconds to change your mind.
//
// The server deletes a scan for good (DELETE /api/scans/{id} removes its folder), so the app waits
// before asking it:
//
//   1. trash(scan)      "Delete" was confirmed. The scan (and the comparisons that use it) are
//                       hidden at once (isHidden), and the bar at the bottom says "Deleted … Undo"
//                       (components/UndoBar.jsx).
//   2. undo(entry)      within UNDO_MS: nothing was deleted, the scan is simply shown again.
//                       The wait stands still while the bar is held (hold(): the pointer is on
//                       it, or the keyboard focus is in it), so there is time to read and decide.
//      finishDelete(id) the real delete of one of them now, the others still waiting (a demo
//                       scan that "Add demo scans" adds again, api/demoScans.js).
//   3. after UNDO_MS    the real delete (library.js deleteScan, or removePair for a comparison).
//                       If the server refuses (still processing, no connection), the scan is shown
//                       again and the bar says why.
//
// A built-in example goes the same way, but nothing is deleted: after UNDO_MS this browser just
// stops listing it (api/examples.js), until restoreExamples() ("Bring them back" on My scans).
//
// Leaving or reloading the page during the wait deletes at once (pagehide), so a deleted scan does
// not come back just because the page was closed quickly. Only this tab knows what is waiting.
//
// Several at once (My scans, "Select"): trashMany(scans) goes the same way with ONE bar, "Deleted
// 3 scans. Undo", and Undo brings all of them back. trash(scan) is trashMany with one scan.
import { hiddenExamples, hideExample, showAllExamples } from "./examples";
import { deleteScan, deleteScanOnLeave, pairsWith, removePair } from "./library";
import { translate } from "../i18n";

export const UNDO_MS = 10_000;

// { key, items, hiddenIds, text, state: "waiting" | "deleting" | "failed", error }
// items: what was deleted together, one for each scan: { scan, single, example, hiddenIds }.
// The entry's hiddenIds are those of all its items.
let entries = [];
const gone = new Set(); // ids deleted while this page was open: hidden until the list reloads
const listeners = new Set();
// The wait of each waiting entry, by key: { timer, until } while it runs, { left } (ms) while held.
const clocks = new Map();

function run(key, ms) {
  clocks.set(key, { timer: setTimeout(() => commit(key), ms), until: Date.now() + ms });
}

function stop(key) {
  clearTimeout(clocks.get(key)?.timer);
  clocks.delete(key);
}

// Holds the wait of `entry` (held true) or lets it run on from where it stood (false). The bar
// does the same with its timer line (components/UndoBar.jsx).
export function hold(entry, held) {
  const clock = clocks.get(entry.key);
  if (!clock) return; // undone, or already deleting
  if (held && clock.timer != null) {
    clearTimeout(clock.timer);
    clocks.set(entry.key, { left: Math.max(0, clock.until - Date.now()) });
  } else if (!held && clock.timer == null) {
    run(entry.key, clock.left);
  }
}

function set(next) {
  entries = next; // a new array each time, so React (useSyncExternalStore) sees the change
  listeners.forEach((listener) => listener());
}

// For useSyncExternalStore: the bar and the list re-render whenever something here changes.
export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
export const getEntries = () => entries;

// Whether the list should leave this scan or comparison out (waiting to be deleted, or deleted).
export const isHidden = (id) => gone.has(id) || entries.some((e) => e.state !== "failed" && e.hiddenIds.includes(id));

export const trash = (scan) => trashMany([scan]);

// Deletes several scans (and comparisons, and examples) together: one entry, one bar, one Undo.
export function trashMany(scans) {
  if (scans.length === 0) return;
  const items = scans.map((scan) => {
    const single = scan.kind === "single";
    const pairs = single ? pairsWith(scan.id) : [];
    // hiddenIds: the scan and, for a single scan, the comparisons that go with it
    return { scan, single, example: Boolean(scan.example), pairs, hiddenIds: [scan.id, ...pairs.flatMap((p) => [p.id, ...(p.aka ?? [])])] };
  });
  const entry = {
    key: `${scans[0].id}:${Date.now()}`,
    items,
    hiddenIds: [...new Set(items.flatMap((item) => item.hiddenIds))],
    text: items.length === 1 ? oneText(items[0]) : manyText(items),
    state: "waiting",
  };
  run(entry.key, UNDO_MS);
  set([...entries, entry]);
}

// Entries are matched by key: the bar holds copies (each change makes new objects).
export function undo(entry) {
  stop(entry.key);
  set(entries.filter((e) => e.key !== entry.key));
}

// Finishes now the delete of the scan `id` if it waits for Undo; the rest of its bar still waits.
// "Add demo scans" adds a demo scan that waits here again (api/demoScans.js): Undo must not then
// bring back the old one as well. Resolves once it is deleted; throws as the delete would (the scan
// is then listed again).
export async function finishDelete(id) {
  const entry = entries.find((e) => e.state === "waiting" && e.items.some((item) => item.scan.id === id));
  if (!entry) return;
  const item = entry.items.find((one) => one.scan.id === id);
  item.hiddenIds.forEach((hidden) => gone.add(hidden)); // out of the list while it goes
  keepOnly(entry, (one) => one !== item);
  try {
    await remove(item);
  } catch (err) {
    item.hiddenIds.forEach((hidden) => gone.delete(hidden));
    set([...entries]);
    throw err;
  }
}

// The waiting `entry` with only its items that pass `keep`: its bar's text says so, and with none
// left it is gone (nothing to undo).
function keepOnly(entry, keep) {
  const rest = entry.items.filter(keep);
  if (rest.length === entry.items.length) return;
  if (rest.length === 0) {
    stop(entry.key);
    set(entries.filter((e) => e.key !== entry.key));
  } else {
    replace(entry, { items: rest, hiddenIds: [...new Set(rest.flatMap((one) => one.hiddenIds))], text: rest.length === 1 ? oneText(rest[0]) : manyText(rest) });
  }
}

// Lists every removed example again (the list must then load again to show them), also one whose
// removal still waits for Undo: it is not removed after all.
export function restoreExamples() {
  hiddenExamples().forEach((id) => gone.delete(id));
  showAllExamples();
  entries.filter((e) => e.state === "waiting").forEach((entry) => keepOnly(entries.find((e) => e.key === entry.key), (one) => !one.example));
  set([...entries]);
}

// Closes a "could not delete" message.
export const dismiss = (entry) => set(entries.filter((e) => e.key !== entry.key));

async function commit(key) {
  clocks.delete(key);
  const entry = entries.find((e) => e.key === key);
  if (!entry) return; // undone meanwhile
  replace(entry, { state: "deleting" });
  // Every item is tried, also after one of them failed (allSettled waits for all the answers).
  const results = await Promise.allSettled(entry.items.map(remove));
  const failed = [];
  results.forEach((result, i) => {
    const item = entry.items[i];
    if (result.status === "fulfilled") item.hiddenIds.forEach((id) => gone.add(id));
    else failed.push({ ...item, error: result.reason });
  });
  if (failed.length === 0) return set(entries.filter((e) => e.key !== entry.key));
  // The ones that worked stay gone (`gone`); the others are shown again (isHidden skips a failed
  // entry), and the bar says how many and why.
  replace(entry, { state: "failed", error: failed[0].error, text: failureText(failed, entry.items.length) });
}

// The real delete of one item. A comparison that went with its scan a moment ago (both were
// chosen) is simply not there any more: removePair then does nothing, which is fine.
async function remove({ scan, single, example }) {
  if (example) hideExample(scan.id);
  else if (single) await deleteScan(scan.id);
  else removePair(scan.id);
}

function replace(entry, fields) {
  set(entries.map((e) => (e.key === entry.key ? { ...e, ...fields } : e)));
}

// The page is closing: whatever is still waiting is deleted now, without waiting for the answer.
if (typeof window !== "undefined") {
  addEventListener("pagehide", () => {
    for (const entry of entries) {
      if (entry.state !== "waiting") continue;
      stop(entry.key);
      for (const { scan, single, example } of entry.items) {
        if (example) hideExample(scan.id);
        else if (single) deleteScanOnLeave(scan.id);
        else removePair(scan.id);
      }
    }
  });
}

// The bar's text for one scan, comparison or example.
const oneText = ({ scan, single, pairs }) => (single ? deletedText(scan.name, pairs) : translate("scans.trash.removed", { name: scan.name }));

// The bar's text for several. Only your own scans are really deleted (on the server); comparisons
// and examples are taken off the list, so the words differ: "Deleted 3 scans.", "Removed 2
// comparisons from My scans.", "Deleted 2 scans and removed 1 more from My scans."
function manyText(items) {
  const scans = items.filter(isOwnScan);
  const others = items.length - scans.length;
  if (others === 0) {
    // comparisons that go with the scans without having been chosen themselves
    const chosen = new Set(items.map((item) => item.scan.id));
    const extra = new Set(scans.flatMap((item) => item.pairs.map((p) => p.id)).filter((id) => !chosen.has(id))).size;
    return extra === 0 ? translate("scans.trash.deletedScans", { count: scans.length }) : translate("scans.trash.deletedScansWith", { count: scans.length, comparisons: count(extra, "comparison") });
  }
  if (scans.length === 0) return translate("scans.trash.removedMany", { what: count(others, kindOf(items)) });
  return translate("scans.trash.deletedAndRemoved", { scans: count(scans.length, "scan"), count: others });
}

// One of your own scans: the only kind the server deletes.
const isOwnScan = (item) => item.single && !item.example;

// "1 scan", "3 scans" (`word`: scan, comparison or example).
const count = (n, word) => translate(`scans.count.${word}.${n === 1 ? "one" : "other"}`, { count: n });

// What to call a group that holds no scan of your own.
function kindOf(items) {
  if (items.every((item) => item.example)) return "example";
  if (items.every((item) => !item.example)) return "comparison";
  return "scan"; // examples and comparisons mixed: the list's own word for everything in it
}

function deletedText(name, pairs) {
  if (pairs.length === 0) return translate("scans.trash.deleted", { name });
  if (pairs.length === 1) return translate("scans.trash.deletedWithOne", { name, comparison: pairs[0].name });
  return translate("scans.trash.deletedWithMany", { name, count: pairs.length });
}

// The bar's text when the server refused some (or all) of `total` items. `failed`: those items,
// each with its error.
function failureText(failed, total) {
  const [first] = failed;
  if (total === 1) return failure(first.error, first.scan.name, first.single);
  const done = total - failed.length;
  const start = done > 0 ? translate("scans.trash.deletedSome", { done, total }) : "";
  if (failed.length === 1) return start + failure(first.error, first.scan.name, first.single);
  const reasons = failed.map((item) => reason(item.error));
  const what = translate("scans.trash.couldNotMany", { count: failed.length });
  // The same reason for all of them is said once; different ones are listed by name.
  if (reasons.every((r) => r === reasons[0])) return translate("scans.trash.failedMany", { start, what, reasons: reasons[0] });
  return translate("scans.trash.failedMany", { start, what, reasons: failed.map((item, i) => translate("scans.trash.namedReason", { name: item.scan.name, reason: reasons[i] })).join(", ") });
}

// Why one delete failed, in a few words (the same cases as failure() below).
function reason(error) {
  if (!error.status) return translate("scans.trash.unreachable");
  if (error.code === "scan_processing") return translate("scans.trash.stillBuilding");
  return String(error.message).replace(/\.$/, "");
}

function failure(error, name, single) {
  const what = translate(single ? "scans.trash.couldNotDelete" : "scans.trash.couldNotRemove", { name });
  if (!error.status) return translate("scans.trash.failUnreachable", { what });
  if (error.code === "scan_processing") return translate("scans.trash.failBuilding", { what });
  return `${what}: ${error.message}${error.hint ? ` ${error.hint}` : ""}`;
}
