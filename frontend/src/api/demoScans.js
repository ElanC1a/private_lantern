// "Add demo scans" on My scans: the demo scans (api/demoBundle.js) imported as real scans on the
// server, as an uploaded scan's zip is (POST /api/scans/bundle/uploads, api/scans.js uploadBundle),
// so they can be dragged onto each other and compared like any scan. Each is listed with its demo
// key (library.js saveDemoScan): one that is listed already is not added again; a deleted one is.
import { get } from "./http";
import { deleteScan, demoEntries, saveDemoScan } from "./library";
import { uploadBundle } from "./scans";
import { finishDelete, isHidden } from "./trash";
import { DEMO_SCANS, demoBundle, demoCreatedAt } from "./demoBundle";
import { translate } from "../i18n";

export { DEMO_SCANS };

// A file the app ships for the example rooms (public/demo/), as bytes.
async function read(path) {
  const res = await fetch(`${import.meta.env.BASE_URL}demo/${path}`);
  if (!res.ok) throw Object.assign(new Error(translate("scans.demo.fileError", { path, status: res.status })), { hint: translate("scans.demo.reloadHint") });
  return new Uint8Array(await res.arrayBuffer());
}

// The demo scans that `cards` (My scans' list, deleted ones left out) does not hold. A card's
// `demoKey` is its entry's `demo` (api/scans.js getScans; the examples' `demo` is something else).
export const missingDemoScans = (cards) => DEMO_SCANS.filter((spec) => !cards.some((card) => card.demoKey === spec.key));

// Whether the demo scan `spec` is in My scans and still on the server. A listed one the server
// no longer has is forgotten here, so it can be added again.
// One that was deleted and waits for Undo is deleted for good first (api/trash.js finishDelete):
// adding it again replaces it, so Undo cannot bring back a second copy.
async function present(spec) {
  for (const waiting of demoEntries().filter((e) => e.demo === spec.key)) await finishDelete(waiting.id);
  const entry = demoEntries().find((e) => e.demo === spec.key && !isHidden(e.id));
  if (!entry) return false;
  try {
    await get(`/api/scans/${entry.id}`);
    return true;
  } catch (err) {
    if (err.status !== 404) throw err;
    await deleteScan(entry.id); // a 404: only forgets it here
    return false;
  }
}

// Adds the demo scans that are not in My scans yet, one after the other. onProgress({ index,
// total, name, sent, size }) while each goes up. Resolves to the entries added (none when all were
// there). Asked again while it runs, it returns the same promise. Another tab of this browser
// asking at the same time waits for this one (a Web Lock), then finds them there and adds none.
let running = null;
export function addDemoScans({ onProgress } = {}) {
  running ??= alone(() => add(onProgress)).finally(() => (running = null));
  return running;
}

// Runs `task` while no other tab of this browser runs it (navigator.locks), or simply runs it.
const LOCK = "roomreset.addDemoScans";
const alone = (task) => (typeof navigator !== "undefined" && navigator.locks?.request ? navigator.locks.request(LOCK, task) : task());

async function add(onProgress) {
  const missing = [];
  for (const spec of DEMO_SCANS) if (!(await present(spec))) missing.push(spec);
  const added = [];
  for (const [index, spec] of missing.entries()) {
    const name = translate(spec.nameKey); // its name in My scans, in the language chosen now
    onProgress?.({ index, total: missing.length, name, sent: 0, size: 0 });
    const zip = await demoBundle(spec, read);
    const upload = uploadBundle(zip, { onProgress: (sent, size) => onProgress?.({ index, total: missing.length, name, sent, size }) });
    const scan = await upload.done;
    added.push(saveDemoScan(scan, { demo: spec.key, name, createdAt: demoCreatedAt(spec, demoEntries()) }));
  }
  return added;
}
