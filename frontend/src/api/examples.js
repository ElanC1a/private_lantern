// The built-in examples (mocks/scans.js) on My scans: whether they are listed at all, and which
// ones the person removed.
//
// They are not listed until asked for: "Add demo scans" on My scans, or "Explore rooms" (Welcome)
// and "Explore example rooms" (About), turn them on for this browser (showExamples), and so do
// demo scans in the library. From then on they are listed under Comparisons, as the demo scans
// are under Scans.
//
// An example is part of the app, so it cannot really be deleted: this browser only remembers not
// to list it (localStorage, like the rest of the library). Its page still opens by its link,
// listed or not, and "Bring them back" on My scans lists every example again.
import { demoEntries } from "./library";
import { readSetting, writeSetting } from "../utils/storage";

const SHOWN = "roomreset.examples"; // "shown" once asked for
const KEY = "roomreset.hiddenExamples"; // a JSON array of example ids

// Asked for while the browser's storage is blocked: listed until the page is closed.
let shownHere = false;

// Asked for once, they stay on: deleting scans never turns them off (only removing them one by one,
// which "Bring them back" undoes). Demo scans in the library count as asked for too (they were
// added before this setting was): that is written down the first time it is seen, so the examples
// stay when those demo scans are deleted later.
export function examplesShown() {
  if (shownHere || readSetting(SHOWN) === "shown") return true;
  if (demoEntries().length === 0) return false;
  showExamples();
  return true;
}

export function showExamples() {
  shownHere = true;
  writeSetting(SHOWN, "shown");
}

export function hiddenExamples() {
  try {
    const ids = JSON.parse(readSetting(KEY));
    return Array.isArray(ids) ? ids : [];
  } catch {
    return [];
  }
}

export const isExampleHidden = (id) => hiddenExamples().includes(id);

// Whether My scans lists the example: examples are on and this one was not removed.
export const isExampleListed = (id) => examplesShown() && !isExampleHidden(id);

// The examples removed from a list that shows examples ("Bring them back"); none while it shows none.
export const removedExamples = () => (examplesShown() ? hiddenExamples() : []);

export function hideExample(id) {
  writeSetting(KEY, JSON.stringify([...new Set([...hiddenExamples(), id])]));
}

export function showAllExamples() {
  writeSetting(KEY, "[]");
}
