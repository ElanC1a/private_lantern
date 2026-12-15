// Backend calls for the My scans list (with importing a scan's zip) and New scan's Upload mode, so pages
// never call fetch() themselves. The real pipeline (scans, uploads, comparisons) lives in
// library.js; this file adds the list and the zips (the video check is in videoRules.js).
import { MOCK_SCANS } from "../mocks/scans";
import { examplesShown, hiddenExamples } from "./examples";
import { isHidden } from "./trash";
import { API_URL } from "./config";
import { getPairStatus, getScanStatus, loadPairs, loadScans, scanName } from "./library";
import { withExampleName } from "./names";
import { uploadInParts } from "./partUpload";
import { readStoredText, readZipIndex } from "../utils/zipIndex";
import { translate } from "../i18n";

// Where a scan's zip is (GET /api/scans/{id}/bundle): everything the server keeps of it (photos,
// points, cameras, model, surface, ...), made while it downloads. `name` is the file name the
// browser saves it under (".zip" is added; the server keeps only safe characters).
export function scanBundleUrl(id, name) {
  const query = name ? `?${new URLSearchParams({ name })}` : "";
  return `${API_URL}/api/scans/${encodeURIComponent(id)}/bundle${query}`;
}

// " 2026-12-06": with the name, so unnamed scans do not all download as "Scan.zip".
export const dayOf = (createdAt) => (createdAt ? ` ${createdAt.slice(0, 10)}` : "");

// The zips of one scan or comparison, one per scan: [{ id, which: "scan" | "before" | "after",
// name }] (name: the file name, without ".zip"). `scan`: a My scans card (a comparison has
// scanIds) or the viewer's scan (before and after). None for a built-in example (no files on the
// server) or while it is processing (nothing to download yet).
export function scanZips(scan) {
  if (scan.example || scan.status === "processing") return [];
  const day = dayOf(scan.createdAt);
  if (scan.kind === "single") return [{ id: scan.id, which: "scan", name: `${scan.name}${day}` }];
  const [before, after] = scan.scanIds ?? [scan.before, scan.after];
  return [
    before && { id: before, which: "before", name: `${translate("recording.download.beforeFile", { name: scan.name })}${day}` },
    after && { id: after, which: "after", name: `${translate("recording.download.afterFile", { name: scan.name })}${day}` },
  ].filter(Boolean);
}

// What "Download" in the selection bar of My scans fetches for the chosen cards: every scan's own
// zip, each scan once (a comparison brings its two scans). `skipped`: the chosen cards that have
// none (examples, or still processing), by kind. { files: [{ id, which, name }], skipped: {
// examples, processing } }
export function downloadsOf(cards) {
  const files = [];
  const skipped = { examples: 0, processing: 0 };
  for (const card of cards) {
    const zips = scanZips(card);
    if (!zips.length) skipped[card.example ? "examples" : "processing"]++;
    for (const zip of zips) if (!files.some((f) => f.id === zip.id)) files.push(zip);
  }
  return { files, skipped };
}

// ---------- importing a scan's zip (the Upload button of My scans) ----------

// What the server takes (backend/api/bundle.py MAX_BUNDLE_BYTES). It goes up in parts, each far
// below the ingress's body limit (8 MiB).
export const BUNDLE_MAX_BYTES = 512 * 1024 * 1024;
const refuse = (code, message, hint = translate("scans.bundle.hint")) => ({ error: { code, message, hint } });

// Looks at a chosen file before it is uploaded: a .zip of a sensible size whose list of files
// is a scan's. Reads only the zip's directory and bundle.json (utils/zipIndex.js). Resolves to
// { manifest } (bundle.json: { scan_id, mode, name, version, … }, or null for zips from before
// it) or { error: { code, message, hint } } in the server's words. Whatever cannot be told here
// is left to the server, which checks everything again.
export async function checkBundle(file) {
  if (!/\.zip$/i.test(file.name)) return refuse("not_a_zip", translate("scans.bundle.notZip", { name: file.name }));
  if (file.size === 0) return refuse("bundle_empty", translate("scans.bundle.empty"));
  if (file.size > BUNDLE_MAX_BYTES) {
    return refuse("bundle_too_large", translate("scans.bundle.tooLarge", { size: Math.round(file.size / 1e6), max: BUNDLE_MAX_BYTES / 2 ** 20 }), translate("scans.bundle.tooLargeHint"));
  }
  let entries;
  try {
    entries = await readZipIndex(file);
  } catch {
    return { manifest: null }; // the server tells what is wrong with it
  }
  if (!entries) return refuse("not_a_zip", translate("scans.bundle.notArchive"));
  // As the server: macOS's extras are left out, and one folder at the top (a zip of the unpacked folder) is looked into.
  let files = entries.filter((e) => !e.name.endsWith("/") && !e.name.startsWith("__MACOSX/") && !e.name.split("/").some((part) => part.startsWith(".")));
  if (!files.length) return refuse("bundle_empty", translate("scans.bundle.emptyArchive"));
  const top = files[0].name.split("/")[0] + "/";
  const wrapped = !files.some((e) => e.name === "status.json" || e.name === "bundle.json") && files.every((e) => e.name.startsWith(top));
  if (wrapped) files = files.map((e) => ({ ...e, name: e.name.slice(top.length) }));
  const names = new Set(files.map((e) => e.name));
  if (!names.has("status.json") && !files.some((e) => /^frames\/frame_\d{5}\.jpg$/.test(e.name))) {
    return refuse("not_a_scan", translate("scans.bundle.notScan"));
  }
  const entry = files.find((e) => e.name === "bundle.json");
  try {
    const manifest = entry ? JSON.parse(await readStoredText(file, entry)) : null;
    return { manifest: manifest?.format === "roomreset-scan" ? manifest : null };
  } catch {
    return { manifest: null };
  }
}

// Uploads the zip in 8 MiB parts (api/partUpload.js: the deployed ingress refuses larger
// requests), then the server checks it and unpacks it as a new scan (a new id, always): POST
// /api/scans/bundle/uploads/{id}/finish, which answers as POST /api/scans/bundle does. onProgress(sent,
// total) while it goes up, then onSent() while the server checks and unpacks it (a few seconds).
// Returns { done, cancel }: `done` resolves to the scan as GET /api/scans/{id} answers it, plus
// { mode, name, source_id, bundle_version } from the zip; it rejects with an Error carrying the
// server's .code, .message and .hint (code "cancelled" after cancel()).
export function uploadBundle(file, { onProgress, onSent } = {}) {
  return uploadInParts(file, `${API_URL}/api/scans/bundle/uploads`, { onProgress, onSent, describe: bundleError });
}

function bundleError(status, response) {
  const detail = response?.detail;
  const failure = (message, fields) => Object.assign(new Error(message), { status, ...fields });
  if (detail?.message) return failure(detail.message, { code: detail.code, hint: detail.hint });
  // A proxy in front of the API (its own page, no JSON) or a crash.
  if (status === 413) return failure(translate("scans.bundle.serverTooLarge"), { code: "bundle_too_large", hint: translate("scans.bundle.maxHint", { max: BUNDLE_MAX_BYTES / 2 ** 20 }) });
  return failure(translate("scans.bundle.serverError", { status }), { code: "server_error", hint: translate("scans.bundle.retryLater") });
}

// The name an imported scan gets in My scans: the one it had (bundle.json), else the zip's
// file name; without the day "Download scan" adds and the " (1)" of a second download. Null
// for a zip that was never named ("scan-<id>.zip"): then it is called after its mode ("AR scan").
export function bundleScanName(manifestName, fileName) {
  const raw = manifestName || fileName.replace(/\.zip$/i, "");
  const name = raw.replace(/\s*\(\d+\)$/, "").replace(/\s+\d{4}-\d{2}-\d{2}$/, "").trim();
  return !name || /^scan-(?:[0-9a-f]{32}|[0-9a-f]{64})$/.test(name) ? null : name.slice(0, 120);
}

// The library of this browser (real, newest first): every scan, however it was recorded, and
// every comparison (library.js), then the built-in examples once they were asked for, but for the
// ones the person removed (examples.js).
//
// Two scans that are compared move into their comparison: they leave the Scans tab (the library
// and the server keep them: the comparison needs them, and its page links to them). Each scan's
// card says which comparisons hold it, `comparedIn` (ids): those that use it and are being made
// or done. A failed one (or one stopped by a scan that needs more footage) holds nothing, so its
// scans come back, to be compared with another; so does removing the comparison (library.js
// removePair: it is no longer in the library). isListed() below decides from that.
const HOLDING = new Set(["processing", "ready"]); // a comparison being made, or made

export async function getScans() {
  const card = (entry, fields) => ({ id: entry.id, createdAt: entry.createdAt, sizeMb: 0, changes: null, progress: null, error: null, ...fields });
  const status = async (base, ask) => {
    try {
      return { ...base, ...(await ask()) };
    } catch (err) {
      if (err.status === 404) return null; // deleted on the server (or another server): forget it
      return { ...base, status: "failed", recordings: null, error: { message: translate("scans.unreachableStatus", { message: err.message }), recording: null } };
    }
  };
  const real = await Promise.all([
    ...loadPairs().map((pair) => status(card(pair, { name: pair.name, sizeMb: pair.sizeMb, scanIds: [pair.before, pair.after] }), () => getPairStatus(pair))),
    ...loadScans().map((entry) => status(card(entry, { name: scanName(entry), kind: "single", mode: entry.mode, sizeMb: entry.sizeMb ?? 0, demoKey: entry.demo ?? null }), () => getScanStatus(entry))),
  ]);
  const holders = new Map(); // scan id -> the ids of the comparisons that hold it
  for (const pair of real) {
    if (!pair || pair.kind === "single" || !HOLDING.has(pair.status)) continue;
    for (const id of pair.scanIds ?? []) holders.set(id, [...(holders.get(id) ?? []), pair.id]);
  }
  const newest = real
    .filter(Boolean)
    .map((entry) => (entry.kind === "single" ? { ...entry, comparedIn: holders.get(entry.id) ?? [] } : entry))
    .sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt));
  // The built-in examples only once asked for (api/examples.js), less those removed.
  const removed = hiddenExamples();
  const examples = examplesShown() ? MOCK_SCANS.filter((scan) => !removed.includes(scan.id)) : [];
  return [...newest, ...examples.map((scan) => ({ ...withExampleName(scan), example: true }))];
}

// Whether a getScans() card is still in My scans: not waiting to be deleted (api/trash.js; Undo
// can bring it back). A scan moved into a comparison is (in the comparison).
export const isKept = (card) => !isHidden(card.id);

// Whether My scans lists the card in its tab: kept, and not a scan moved into a comparison that is
// itself kept (a comparison waiting to be removed lets its scans show again at once; Undo takes
// them back in).
export const isListed = (card) => isKept(card) && !(card.comparedIn ?? []).some((id) => !isHidden(id));
