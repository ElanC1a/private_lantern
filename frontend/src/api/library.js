// The library behind My scans. The backend knows scans (POST /api/scans) and comparisons
// (POST /api/comparisons), but not their names, dates or which of them a person keeps, so this
// browser keeps that (localStorage) and drives the steps. Two kinds of entries:
//
//   scan entries        lantern.scans  every recording of a room this browser started, however it
//                                      was made: { id (the scan's), mode: "Upload" | "Live" | "AR"
//                                      | …, name? (the person's), defaultName ("AR scan · 8 Dec,
//                                      14:32"), createdAt, status (last seen), points, sizeMb?,
//                                      durationS?, activeAt? (last sign of the recording page) }.
//   comparison entries  lantern.pairs  two scans of one room, before and after:
//                                      { id, kind: "compare", name, createdAt, before, after,
//                                        comparison (its id, null until both scans are ok),
//                                        aka (ids it was listed under before, for old links) }
//                                      Its id is the server's comparison id; until that exists
//                                      (a scan is still processing) "<before>~<after>" (pendingId).
//                                      Older Upload pairs (no `kind`, a before and an after video
//                                      uploaded together; id = the before scan's) and comparisons
//                                      made before pendingId (a "c…" id made up here) live here too.
//
// Entries are read and written only through the functions of this module (loadScans, findScan,
// isSaved, addScan, saveScan, refreshScan, loadPairs, findPair, comparePair, getPairStatus, …), so that
// keeping the library on the server instead changes this file only.
//
// Every recording takes the same path, whether its frames come from an uploaded video, the live
// service or the AR mode:
//
//   1. a scan                           POST /api/scans (AR: POST /api/xr/scans), and at once
//                                       addScan(): it is in My scans from here on, under a default
//                                       name (or the one typed before starting). A scan's id is the
//                                       only key to it, so a page closed, crashed or left mid-way
//                                       still leaves it listed: "In progress" while the recording
//                                       page keeps touching it (touchScan), else "not finished".
//   2. its frames                       Upload: uploadVideo() below; Live: the live session
//                                       (api/live.js); AR: api/xr.js
//   3. processing                       POST .../process, right away
//   4. renaming or comparing            components/ScanResult.jsx: renameScan(); comparing
//                                       (ComparePicker.jsx, comparePair) adds a comparison entry
//                                       that waits until both scans are ok. Both work while the
//                                       scan is still processing.
//   5. getScanStatus / getPairStatus    every few seconds, from My scans and the viewer; once both
//                                       scans of a comparison are ok it asks for the comparison
//
// Deleting (deleteScan) removes a scan from the server and from here, with the comparisons that use
// it; a comparison is only removed from the list (removePair), since the server cannot delete one.
// Both wait a few seconds first, so the person can undo (api/trash.js).
//
// Step 5 runs whenever My scans is open, so a comparison whose page was closed mid-way still gets
// made the next time the list is opened. Entries are only listed in the browser that made them.
import { API_URL } from "./config";
import { del, get, post } from "./http";
import { forgetNames } from "./names";
import { rateLimitWait, sleep } from "./rateLimit";
import { forgetTwins } from "./twin";
import { splitVideo } from "./videoFrames";
import { locale as currentLocale, translate } from "../i18n";

const SCANS_KEY = "lantern.scans";
const PAIRS_KEY = "lantern.pairs";
const UPLOADS_AT_ONCE = 4;

// Entries this browser could not store (storage blocked or full), by key and id. They last as
// long as the page: the scan is listed, renamed and compared all the same until it is closed, and
// the page says so, with the scan's link to bookmark (isStored).
const unstored = { [SCANS_KEY]: new Map(), [PAIRS_KEY]: new Map() };

function stored(key) {
  try {
    const list = JSON.parse(localStorage.getItem(key));
    return Array.isArray(list) ? list : [];
  } catch {
    return []; // private window or blocked storage: no history
  }
}

function load(key) {
  const list = stored(key).map((e) => unstored[key].get(e.id) ?? e);
  return [...list, ...[...unstored[key].values()].filter((e) => !list.some((s) => s.id === e.id))];
}

// Puts `entry` in place of the one with `replaces` (default: its own id; or several ids), or adds it. Returns
// whether it was stored; if not, it is kept for this page only (unstored).
function save(key, entry, replaces = entry.id) {
  const gone = [replaces].flat(); // one id, or several
  const others = stored(key).filter((e) => e.id !== entry.id && !gone.includes(e.id));
  gone.forEach((id) => unstored[key].delete(id));
  try {
    localStorage.setItem(key, JSON.stringify([...others, entry]));
    unstored[key].delete(entry.id);
    return true;
  } catch {
    unstored[key].set(entry.id, entry); // storage full or blocked: it still works on this page
    return false;
  }
}

// ---------- scan entries ----------

export const loadScans = () => load(SCANS_KEY);
export const findScan = (id) => loadScans().find((s) => s.id === id) ?? null;
export const isSaved = (id) => Boolean(findScan(id));
// Whether the entry is in the browser's storage, not only kept for this page (storage blocked).
export const isStored = (id) => stored(SCANS_KEY).some((s) => s.id === id);
export const scanName = (entry) => entry.name || entry.defaultName || (entry.mode ? translate("scans.modeScan", { mode: entry.mode }) : translate("scans.scan"));

const NAME_MAX = 80; // as the rename fields' maxLength
// What a default name starts with, in the language chosen when the scan is made.
const kindName = (mode) => (mode === "AR" || mode === "Live" ? translate("scans.modeScan", { mode }) : mode === "Upload" ? translate("scans.video") : translate("scans.scan"));

// The name a new scan gets until the person gives it one: "AR scan · 8 Dec, 14:32" (the date in
// this browser's language and time zone, or `locale` and `timeZone`), and for an uploaded video
// its file name: "Video · IMG_1234".
export function defaultScanName({ mode = null, fileName = null } = {}, date = new Date(), { locale = currentLocale(), timeZone } = {}) {
  const kind = kindName(mode);
  const file = fileName?.replace(/\.[^.]{1,5}$/, "").trim();
  if (file) return `${kind} · ${file}`.slice(0, NAME_MAX);
  const day = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", timeZone }).format(date);
  const time = new Intl.DateTimeFormat(locale, { hour: "numeric", minute: "2-digit", timeZone }).format(date);
  return `${kind} · ${day}, ${time}`;
}

// `name`, or "name (2)", "name (3)", … if a name in `taken` is the same (ignoring case).
export function uniqueName(name, taken) {
  const used = new Set(taken.map((n) => n.trim().toLowerCase()));
  for (let n = 1; ; n++) {
    const suffix = n === 1 ? "" : ` (${n})`;
    const candidate = name.slice(0, NAME_MAX - suffix.length).trimEnd() + suffix;
    if (!used.has(candidate.toLowerCase())) return candidate;
  }
}

// A new scan entry: `fields` = { mode, name?, fileName?, sizeMb?, durationS? }. Named `name` if
// the person typed one, else defaultScanName(); either is made unique among the listed scans.
function newEntry(id, { mode = null, name, fileName, sizeMb, durationS } = {}) {
  const date = new Date();
  const taken = loadScans().map(scanName);
  const typed = name?.trim();
  const entry = { id, mode, createdAt: date.toISOString(), defaultName: uniqueName(defaultScanName({ mode, fileName }, date), taken) };
  if (typed) entry.name = uniqueName(typed, taken);
  if (sizeMb != null) entry.sizeMb = sizeMb;
  if (durationS != null) entry.durationS = durationS;
  return entry;
}

// Step 1: puts a scan the server has just created in My scans, before any frame goes up, so it
// is not lost when the page is closed, crashes or is left. `scan` is what the create call answered
// ({ id, status }), `fields` as newEntry's. Idempotent: a scan that is listed already (a create
// retried, Live's "Scan more", a re-render) stays as it is. Returns { entry, stored }; stored is
// false where this browser keeps no data: the entry then lasts only as long as the page.
export function addScan(scan, fields = {}) {
  const known = findScan(scan.id);
  if (known) return { entry: known, stored: isStored(scan.id) };
  const entry = { ...newEntry(scan.id, fields), status: scan.status ?? "collecting", points: scan.num_points ?? 0, activeAt: new Date().toISOString() };
  return { entry, stored: save(SCANS_KEY, entry) };
}

// The recording page is still at it (frames going up): touched at most every TOUCH_MS. Until
// ACTIVE_MS after the last touch a scan that is still collecting frames is listed "In progress",
// after that as not finished (getScanStatus).
const TOUCH_MS = 5_000;
export const ACTIVE_MS = 60_000;
const touched = new Map();

export function touchScan(id) {
  const now = Date.now();
  if (!id || now - (touched.get(id) ?? 0) < TOUCH_MS) return;
  touched.set(id, now);
  const known = findScan(id);
  if (known) save(SCANS_KEY, { ...known, activeAt: new Date(now).toISOString() });
}

// Names (or renames) a scan in My scans; an empty name goes back to its default ("AR scan · 8 Dec,
// 14:32"). Like the rest of the library, only in this browser. Returns the entry, or null when it
// is not in My scans.
export function renameScan(id, name) {
  const known = findScan(id);
  if (!known) return null;
  const entry = { ...known, name: name.trim().slice(0, NAME_MAX) || undefined };
  save(SCANS_KEY, entry);
  return entry;
}

// Puts a scan that this browser did not start in My scans (opened by its link, or imported from
// a zip), or keeps it there. `fields` as newEntry's. A scan listed before keeps its mode, name and
// date. Resolves to the entry.
export async function saveScan(id, fields = {}) {
  keepScan(await get(`/api/scans/${id}`), fields); // and the scan exists
  return findScan(id);
}

// Puts an imported demo scan in My scans (api/demoScans.js): `scan` as the import answered,
// `demo` its key in DEMO_SCANS (api/demoBundle.js), which marks the card and keeps it from being
// added twice, `name` and `createdAt` as the demo sets them. Returns the entry.
export function saveDemoScan(scan, { demo, name, createdAt }) {
  const taken = loadScans().filter((s) => s.id !== scan.id).map(scanName);
  const entry = { id: scan.id, mode: scan.mode ?? "Upload", createdAt, defaultName: uniqueName(name, taken), demo, status: scan.status, points: scan.num_points ?? 0 };
  save(SCANS_KEY, entry);
  return entry;
}

// The demo scans in My scans: their entries ({ id, demo, createdAt, … }).
export const demoEntries = () => loadScans().filter((s) => s.demo);

// The same, with the scan as GET /api/scans/{id} answered.
function keepScan(scan, fields) {
  const known = findScan(scan.id) ?? newEntry(scan.id, fields);
  save(SCANS_KEY, { ...known, status: scan.status, points: scan.num_points });
}

// Keeps a listed scan's status and size up to date (`scan` as GET /api/scans/{id} answered); the
// list and the compare picker show them. A scan that is not listed (opened by its link) is not added.
export function refreshScan(scan) {
  const known = findScan(scan.id);
  if (!known || (known.status === scan.status && known.points === scan.num_points)) return;
  save(SCANS_KEY, { ...known, status: scan.status, points: scan.num_points });
}

// Where one scan is, in the shape the My scans cards and the viewer use (see mocks/scans.js):
// { kind: "single", status: "processing" | "ready" | "incomplete" | "failed", progress, error,
//   model: { frames, registered, points }, preview }. `preview` is the newest preview's info
// (scan.preview): fetch the preview when its version changes. Also refreshes the kept status.
export async function getScanStatus(entry) {
  const scan = await get(`/api/scans/${entry.id}`);
  refreshScan(scan); // a scan opened by its link is not added
  const base = {
    kind: "single",
    mode: entry.mode ?? null,
    durationS: entry.durationS ?? null,
    model: { frames: scan.num_frames, registered: scan.num_registered, points: scan.num_points },
    preview: scan.preview ?? null,
    changes: null,
    comparison: null,
  };
  switch (scan.status) {
    case "ok":
      return { ...base, status: "ready" };
    case "incomplete":
    case "failed":
      return { ...base, status: scan.status, error: { ...scan.error, recording: null } };
    case "processing": {
      // No progress yet: the server's one job queue is busy with another scan.
      const step = scan.progress?.message ?? translate("scans.card.waiting");
      return { ...base, status: "processing", progress: { step, percent: 99 * scanFraction(scan) } };
    }
    default: // "collecting": its frames are still going up, or the page left before processing
      if (stillRecording(entry)) {
        return { ...base, status: "processing", progress: { step: translate(entry.mode === "Upload" ? "scans.progress.uploadingVideo" : "scans.progress.recording"), percent: 0 } };
      }
      return { ...base, status: "failed", error: { code: "upload_unfinished", message: translate("scans.error.notFinished"), hint: translate("scans.error.startNew"), recording: null } };
  }
}

// Whether the page recording this scan touched it lately (touchScan).
const stillRecording = (entry) => Boolean(entry.activeAt) && Date.now() - new Date(entry.activeAt) < ACTIVE_MS;

// ---------- uploading a video (the Upload mode's step 2) ----------

// Uploads one video into the scan and starts processing it. `check` is what videoRules.js
// checkVideo found: route "browser" splits it into frames here and uploads them; route "server"
// (this browser cannot play it) uploads the video whole, in parts, and the server splits it. If
// the browser split fails before any frame went up, the video goes up whole instead.
// onProgress({ picked, kept, uploaded, total, whole }): stretches of the video looked at (of
// `total`), frames kept and uploaded so far; for a whole video `uploaded` of `total` bytes. Resolves to { durationS, frames, scan } with `scan` the processing scan.
// Goes on when the page is left inside the app, so it touches the scan's entry while it goes
// (touchScan: My scans lists it "In progress") and stores its new status once it is processing.
export async function uploadVideo(scanId, file, check, rules, onProgress) {
  const progress = (state) => {
    touchScan(scanId);
    onProgress(state);
  };
  const processing = (scan) => (refreshScan(scan), scan);
  if (check.route === "browser") {
    try {
      const video = await uploadFrames(scanId, file, rules, progress);
      return { durationS: video.durationS, frames: video.total, scan: processing(await post(`/api/scans/${scanId}/process`)) };
    } catch (err) {
      if (!err.noFrames || err.unusable) throw err;
    }
  }
  await uploadWholeVideo(scanId, file, progress);
  return { durationS: check.durationS, frames: null, scan: processing(await post(`/api/scans/${scanId}/video/process`)) };
}

// Splits the video here and uploads every frame while it goes.
async function uploadFrames(scanId, file, rules, onProgress) {
  const inFlight = new Set();
  const state = { picked: 0, kept: 0, uploaded: 0, total: 0 };
  let failure = null;

  const video = await splitVideo(file, rules, {
    onFrame: async (blob, index, total) => {
      state.total = total;
      state.kept++;
      if (failure) throw failure;
      while (inFlight.size >= UPLOADS_AT_ONCE) await Promise.race(inFlight);
      const form = new FormData();
      form.append("file", blob, `frame_${index}.jpg`);
      const upload = post(`/api/scans/${scanId}/frames`, form)
        .then(() => {
          state.uploaded++;
          onProgress({ ...state });
        })
        .catch((err) => (failure ??= err))
        .finally(() => inFlight.delete(upload));
      inFlight.add(upload);
    },
    onProgress: (picked, total) => {
      Object.assign(state, { picked, total });
      onProgress({ ...state });
    },
  });
  await Promise.all(inFlight);
  if (failure) throw failure;
  return video;
}

// The whole video in parts of 8 MB (PUT /api/scans/{id}/video?offset=…): small requests pass any
// proxy's body limit, and a part that fails is sent again (3 tries) instead of the whole video.
const PART_BYTES = 8 * 1024 * 1024;

async function uploadWholeVideo(scanId, file, onProgress) {
  for (let offset = 0; offset < file.size; ) {
    const part = file.slice(offset, offset + PART_BYTES);
    let received = null;
    let limited = 0;
    for (let attempt = 1; received === null; attempt++) {
      try {
        const res = await fetch(`${API_URL}/api/scans/${scanId}/video?offset=${offset}`, { method: "PUT", body: part, headers: { "Content-Type": "application/octet-stream" } });
        const body = await res.json().catch(() => null);
        const wait = rateLimitWait(res.status, body?.detail?.code, res.headers.get("Retry-After"));
        if (wait !== null && limited++ < 5) {
          attempt--; // refused for its rate, not handled (backend/api/ratelimit.py): send it again later
          await sleep(wait);
          continue;
        }
        if (!res.ok) throw Object.assign(new Error(body?.detail?.message ?? `HTTP ${res.status}`), { hint: body?.detail?.hint, status: res.status });
        received = body.received;
      } catch (err) {
        if (attempt >= 3 || (err.status && err.status < 500)) throw err.status ? err : Object.assign(new Error(translate("scans.error.uploadFailed")), { hint: translate("scans.error.tryAgain") });
      }
    }
    offset = received;
    onProgress({ picked: offset, kept: 0, uploaded: offset, total: file.size, whole: true });
  }
}

// ---------- comparison entries ----------

export const loadPairs = () => load(PAIRS_KEY);
// By its id, or an id it had before its comparison existed (a link opened earlier).
export const findPair = (id) => loadPairs().find((p) => p.id === id || p.aka?.includes(id)) ?? null;
const savePair = (pair, replaces) => save(PAIRS_KEY, pair, replaces);

// Renames a comparison in My scans. It always has a name (it was asked for when comparing), so
// an empty one changes nothing. Resolves to the entry, or null when it is not in My scans.
export function renamePair(id, name) {
  const known = findPair(id);
  if (!known || !name.trim()) return known;
  const pair = { ...known, name: name.trim() };
  savePair(pair);
  return pair;
}

// A comparison that waits for a scan has no id on the server yet. Instead of making one up here,
// it is known by its two scans: "<before>~<after>" (scan ids never hold a "~"). On another device
// the link still finds the comparison on the server once it exists (viewer.js pairFor).
const pendingId = (before, after) => `${before}~${after}`;
export function pendingScans(id) {
  const [before, after, rest] = id.split("~");
  return before && after && rest === undefined ? { before, after } : null;
}

// The server's comparisons of the two scans, newest first (it lists only those of one pair, or of
// one scan: never all of them).
export const comparisonsOf = (before, after) => get(`/api/comparisons?before=${encodeURIComponent(before)}&after=${encodeURIComponent(after)}`);

// The server's comparison of the two scans: one that already exists (another tab or device asked
// first) or a new one. Asked at most once at a time per pair, so My scans and the viewer polling
// together do not start the same comparison twice; a failed one is not reused, it is asked again.
const starting = new Map();
function startComparison(before, after) {
  const key = pendingId(before, after);
  if (!starting.has(key)) {
    const started = comparisonsOf(before, after)
      .then((found) => found.find((c) => c.before === before && c.after === after && c.status !== "failed") ?? post("/api/comparisons", { before, after }))
      .finally(() => starting.delete(key));
    starting.set(key, started);
  }
  return starting.get(key);
}

// Every scan in the library that can still be compared, newest first: scan entries that are ok
// or still processing (a comparison waits for them), and both recordings of each older Upload
// pair. { id, label, createdAt }
export function comparableScans() {
  const time = (iso) => new Date(iso).toLocaleString(currentLocale(), { dateStyle: "medium", timeStyle: "short" });
  // Entries without a status were remembered before processing ones were: those were all ok.
  const singles = loadScans()
    .filter((s) => s.status == null || s.status === "ok" || s.status === "processing")
    .map((s) => ({
      id: s.id,
      createdAt: s.createdAt,
      // A default name ("AR scan · 8 Dec, 14:32") has its date already; an uploaded video's has not.
      label: `${scanName(s)}${!s.name && s.defaultName && s.mode !== "Upload" ? "" : ` · ${time(s.createdAt)}`}${s.status === "processing" ? ` · ${translate("scans.processing")}` : s.points ? ` · ${translate("scans.points", { count: s.points.toLocaleString(currentLocale()) })}` : ""}`,
    }));
  const recordings = loadPairs()
    .filter((p) => p.kind !== "compare") // older Upload pairs; the scans of comparisons are listed above
    .flatMap((p) => ["before", "after"].map((which) => ({ id: p[which], createdAt: p.createdAt, label: `${p.name} (${translate(`scans.${which}`)}) · ${time(p.createdAt)}` })));
  const seen = new Set();
  return [...singles, ...recordings]
    .filter((s) => !seen.has(s.id) && seen.add(s.id))
    .sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt));
}

// What a comparison is called when no name was typed for it, in the language chosen now.
export const comparisonName = () => translate("scans.comparisonName");

// Two scans chosen on My scans as a comparison: "Compare" in the selection bar
// (components/SelectionBar.jsx) or one scan dropped onto another (pages/ScanList.jsx), by the same
// rules as the picker after a recording and in the viewer (ComparePicker.jsx). `chosen`: the My
// scans cards ({ id, kind, example?, name, createdAt }); `comparable`: the ids the picker offers
// (comparableScans). Returns { before, after, name } (ids, the older one before, as the picker
// has it), or { reason } to show instead. Whether the server can still compare them (a scan
// deleted meanwhile, …) comparePair finds out.
export function pairOfChosen(chosen, comparable = comparableScans().map((s) => s.id)) {
  if (chosen.length < 2) return { reason: translate(chosen.length === 1 ? "scans.reason.oneMore" : "scans.reason.two") };
  if (chosen.length > 2) return { reason: translate("scans.reason.onlyTwo") };
  if (chosen.some((card) => card.example)) return { reason: translate("scans.reason.examples") };
  if (chosen.some((card) => card.kind !== "single")) return { reason: translate("scans.reason.comparisons") };
  const missing = chosen.find((card) => !comparable.includes(card.id));
  if (missing) return { reason: translate("scans.reason.noModel", { name: missing.name }) };
  const [before, after] = [...chosen].sort((a, b) => new Date(a.createdAt) - new Date(b.createdAt));
  // Two scans of one room named alike ("Lab" twice): the comparison is called that too.
  return { before: before.id, after: after.id, name: before.name === after.name ? before.name : comparisonName() };
}

// Step 4: compares two scans of one room and keeps the comparison in the library. If both are ok
// the comparison starts now and its id is the entry's (so its link also works on another device,
// see viewer.js pairFor); if one is still processing the entry waits under pendingId, and
// getPairStatus starts the comparison once both are ok. `afterFields` (see saveScan): comparing
// a scan that is not listed yet (opened by its link) adds it as well. Resolves to the entry.
export async function comparePair(name, before, after, afterFields = null) {
  if (before === after) throw new Error(translate("scans.compare.same"));
  const scans = await Promise.all([get(`/api/scans/${before}`), get(`/api/scans/${after}`)]);
  const broken = scans.find((s) => s.status !== "ok" && s.status !== "processing");
  if (broken) {
    const status = ["failed", "incomplete", "collecting"].includes(broken.status) ? translate(`scans.status.${broken.status}`) : broken.status;
    throw Object.assign(new Error(translate(broken.id === before ? "scans.compare.brokenEarlier" : "scans.compare.brokenNew", { status })), { hint: translate("scans.compare.brokenHint") });
  }
  const pending = pendingId(before, after);
  const pair = { id: pending, kind: "compare", name, createdAt: new Date().toISOString(), before, after, comparison: null, sizeMb: 0, videos: {} };
  if (scans.every((s) => s.status === "ok")) {
    pair.id = pair.comparison = (await startComparison(before, after)).id;
    pair.aka = [pending];
  }
  // In place of the entries of the same two scans: one waiting for them, or one that failed (its
  // scans came back to be compared again; the server makes a new comparison then). Their ids stay
  // in `aka`, so their links find this one.
  const earlier = loadPairs().filter((p) => p.before === before && p.after === after);
  const ids = [pending, ...earlier.flatMap((p) => [p.id, ...(p.aka ?? [])])];
  const aka = [...new Set(ids)].filter((id) => id !== pair.id);
  if (aka.length) pair.aka = aka;
  savePair(pair, ids);
  if (afterFields) keepScan(scans[1], afterFields);
  return pair;
}

// Starts the comparison of an entry that was waiting for its scans. From now on the entry is
// listed under the comparison's id (its old id stays in `aka`, so links to it keep working). An
// entry that is not in the library (a link opened on another device) is not added.
async function startPair(pair) {
  const kept = findPair(pair.id);
  if (kept?.comparison) return kept; // another tab started it meanwhile
  const id = (await startComparison(pair.before, pair.after)).id;
  const started = { ...pair, id, comparison: id, aka: [...(pair.aka ?? []), pair.id].filter((old) => old !== id) };
  if (kept) savePair(started, pair.id);
  return started;
}

// Where a comparison is, in the shape the My scans cards and the viewer use (see mocks/scans.js):
// { id, status: "processing" | "ready" | "incomplete" | "failed", progress, error, changes,
//   recordings: { before, after } (frames, registered, points, status, preview) }. `id` is the entry's id now: the comparison's, once it was started here.
export async function getPairStatus(pair) {
  const [before, after] = await Promise.all([get(`/api/scans/${pair.before}`), get(`/api/scans/${pair.after}`)]);
  const recordings = { before: recording(pair, "before", before), after: recording(pair, "after", after) };
  let base = { id: pair.id, recordings, comparison: null };

  for (const [which, scan] of [["before", before], ["after", after]]) {
    if (scan.status === "incomplete" || scan.status === "failed") {
      return { ...base, status: scan.status, error: { ...scan.error, recording: which } };
    }
    if (scan.status === "collecting") {
      return {
        ...base,
        status: "failed",
        error: { code: "upload_unfinished", message: translate("scans.error.uploadUnfinished"), hint: translate("scans.error.startNew"), recording: which },
      };
    }
  }

  if (before.status === "ok" && after.status === "ok") {
    if (!pair.comparison) {
      pair = await startPair(pair);
      base = { ...base, id: pair.id };
    }
    const comparison = await get(`/api/comparisons/${pair.comparison}`);
    if (comparison.status === "ok") return { ...base, status: "ready", comparison, changes: countChanges(comparison.changes) };
    if (comparison.status === "failed") return { ...base, status: "failed", comparison, error: { ...comparison.error, recording: null } };
    return { ...base, status: "processing", progress: { step: translate("scans.progress.comparing"), percent: 97 } };
  }

  // At least one is processing: the server does one at a time, in the order they were started.
  const percent = 47 * scanFraction(before) + 47 * scanFraction(after);
  const current = before.status === "processing" ? ["scans.beforeRecording", before] : ["scans.afterRecording", after];
  const step = translate(current[0], { text: current[1].progress ? current[1].progress.message : translate("scans.progress.waiting") });
  return { ...base, status: "processing", progress: { step, percent } };
}

function recording(pair, which, scan) {
  const video = pair.videos?.[which];
  return {
    durationS: video?.durationS ?? null,
    frames: scan.num_frames,
    registered: scan.num_registered,
    points: scan.num_points,
    status: scan.status, // the server's: "ok", "processing", "failed", …
    preview: scan.preview ?? null, // its newest preview's info (GET /api/scans/{id}/preview)
  };
}

function countChanges(changes) {
  const count = (kind) => changes.filter((c) => c.kind === kind).length;
  return { moved: count("moved"), missing: count("missing"), new: count("new") };
}

// How far one scan's processing is, 0–1, from the stage the backend reports. The weights are
// the measured share of each stage (backend/reconstruction/README.md); good enough for a bar.
function scanFraction(scan) {
  if (scan.status === "ok") return 1;
  const progress = scan.progress;
  if (!progress) return 0;
  switch (progress.stage) {
    case "features":
      return 0.2 * (progress.total ? progress.done / progress.total : 0);
    case "matching":
      return 0.25;
    case "mapping":
      return { cameras: 0.6, refined: 0.7, points: 0.85 }[progress.preview?.source] ?? 0.45;
    case "finishing":
      return 0.95;
    default:
      return 0;
  }
}

// ---------- deleting ----------

// The comparison entries that use the scan: they go when it is deleted.
export const pairsWith = (scanId) => loadPairs().filter((p) => p.before === scanId || p.after === scanId);

// Deletes the scan on the server (DELETE /api/scans/{id}: its frames, model and photos) and
// everything this browser keeps about it: its entry, the comparisons that use it, the names given
// to its objects, its twin comparisons. A scan that is already gone (404) is
// forgotten all the same. Any other error (409 while it is processing, no connection) changes
// nothing and is thrown. Resolves to the comparison entries removed with it.
//
// The server keeps the comparisons of a deleted scan (it has no DELETE for them), but nothing
// lists them any more.
export async function deleteScan(id) {
  try {
    await del(`/api/scans/${id}`);
  } catch (err) {
    if (err.status !== 404) throw err;
  }
  return forgetScan(id);
}

// deleteScan for a page that is closing (api/trash.js): this browser forgets the scan first, then
// asks the server with a request that outlives the page (keepalive), without waiting for it. If
// the server says no, the scan is listed again the next time (getScans finds it still there).
export function deleteScanOnLeave(id) {
  const pairs = forgetScan(id);
  fetch(`${API_URL}/api/scans/${id}`, { method: "DELETE", keepalive: true }).catch(() => {});
  return pairs;
}

function forgetScan(id) {
  const pairs = pairsWith(id);
  pairs.forEach(forget);
  remove(SCANS_KEY, [id]);
  forgetLocal([id], forgetTwins({ scanId: id }));
  return pairs;
}

// Removes a comparison from My scans, here only: the server cannot delete comparisons, and both
// scans stay (each is deleted on its own). Returns the removed entry, or null.
export function removePair(id) {
  const pair = findPair(id);
  if (pair) forget(pair);
  return pair;
}

function forget(pair) {
  const ids = [pair.id, ...(pair.aka ?? [])];
  remove(PAIRS_KEY, ids);
  forgetLocal(ids, forgetTwins({ pairs: [[pair.before, pair.after]] }));
}

function remove(key, ids) {
  ids.forEach((id) => unstored[key].delete(id));
  try {
    localStorage.setItem(key, JSON.stringify(load(key).filter((e) => !ids.includes(e.id))));
  } catch {
    // storage blocked: nothing was kept either
  }
}

// What the viewer kept under a scan's or comparison's ids (/scans/<id>): the names of its changes,
// and the names of the objects of its twin comparisons.
function forgetLocal(ids, twinIds) {
  forgetNames([...ids.map((id) => `changes:${id}`), ...twinIds.map((id) => `twin:${id}`)]);
}
