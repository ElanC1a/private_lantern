import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { isExampleListed } from "../api/examples";
import { findPair, isSaved, renamePair, renameScan, saveScan, scanName } from "../api/library";
import { renameExample, useNames, withNames } from "../api/names";
import { getTwin, startTwin, TWIN_ORDER } from "../api/twin";
import { errorText } from "../api/http";
import { getScan, getScanModel } from "../api/viewer";
import ComparePicker from "../components/ComparePicker";
import ErrorBoundary from "../components/ErrorBoundary";
import DeleteScan from "../components/DeleteScan";
import DownloadScan from "../components/DownloadScan";
import ShareScan from "../components/ShareScan";
import ScanTitle from "../components/ScanTitle";
import WarningBadge from "../components/WarningBadge";
import ChangeList from "../components/viewer/ChangeList";
import PhotoStrip from "../components/viewer/PhotoStrip";
import RoomViewer from "../components/viewer/RoomViewer";
import ScanState, { ScanUnavailable } from "../components/viewer/ScanState";
import { distance, formatLength } from "../components/viewer/scale";
import TwinLayer from "../components/viewer/TwinLayer";
import TwinPanel from "../components/viewer/TwinPanel";
import StateRoom from "../components/room/StateRoom";
import { hasWebGL } from "../utils/device";
import { trapTab } from "../utils/focus";
import { arrowKeys } from "../utils/keys";
import { useChanged } from "../utils/motion";
import { usePageTitle } from "../utils/page";
import { readSetting, writeSetting } from "../utils/storage";
import { useLocale, useT } from "../i18n";
// The keys and buttons that move the 3D view.
import ViewButtons from "../components/viewer/ViewButtons";
import { COMMANDS, createViewBus, keyCommand } from "../components/viewer/viewCommands";
import { TurnLeftIcon, TurnRightIcon } from "../components/Icons";
import "./ScanViewer.css";

const POLL_MS = 3000; // while the scan is processing: ask again, so the progress and preview move

// What went wrong loading the scan or its model, for ScanUnavailable and the model's message:
// the words, and the server's status, code and hint when it answered at all; `lang` when the words
// are the server's (English, api/http.js), for the lang attribute where they are shown.
const problem = (err) => ({ text: errorText(err), status: err?.status, code: err?.code, hint: err?.hint, lang: err?.lang });

// "Look closer": three ways to use the 3D view (RoomViewer's `tool`). Measure only for a scan with a
// real size (an AR scan, components/viewer/scale.js).
const TOOLS = [
  { id: "orbit", labelKey: "viewer.tool.orbit" }, // turn the room from outside
  { id: "walk", labelKey: "viewer.tool.walk" }, // stand in it at eye height and walk
  { id: "measure", labelKey: "viewer.tool.measure" }, // pick two points, read the length
];

// Which direction a key walks in (the Walk tool). event.code names the key's place on the
// keyboard, so W A S D are the same four keys on every layout.
const WALK_KEYS = {
  KeyW: "forward", ArrowUp: "forward",
  KeyS: "back", ArrowDown: "back",
  KeyA: "left", ArrowLeft: "left",
  KeyD: "right", ArrowRight: "right",
};

const MODES = [
  { id: "before", labelKey: "viewer.mode.before" },
  { id: "after", labelKey: "viewer.mode.after" },
  { id: "changes", labelKey: "viewer.mode.changes" },
  { id: "objects", labelKey: "viewer.mode.objects" }, // the digital twin, object by object (api/twin.js); real pairs only
];

// /scans/<id> shows a comparison (before, after and what changed), or a single scan (Upload, Live
// or AR, see api/library.js): its one model, and while it is processing its preview, growing.
export default function ScanViewer() {
  const { id } = useParams(); // the ":id" part of /scans/:id
  const navigate = useNavigate();
  const t = useT();
  const numberLocale = useLocale();

  const [scan, setScan] = useState(null);
  const [model, setModel] = useState(null);
  const [error, setError] = useState(null); // the scan could not be loaded (problem())
  const [modelError, setModelError] = useState(null); // the scan is ready, its 3D model could not be loaded
  const [attempt, setAttempt] = useState(0); // "Try again" asks for the scan (or its model) again
  const [webgl] = useState(hasWebGL); // asked once: can this browser draw 3D at all?
  // The scan's name in the tab. Only the built-in examples may be found by search engines: anyone
  // with a scan's address can open it, so the address must not end up in search results.
  usePageTitle(error ? t("viewer.pageTitle.unavailable") : scan ? scan.name || t("viewer.pageTitle.scan") : t("viewer.pageTitle.loading"), {
    description: scan?.example ? t("viewer.pageDescription", { name: scan.name }) : undefined,
    noindex: !scan?.example,
  });
  const [chosenMode, setMode] = useState("changes");
  const [selected, setSelected] = useState(null); // index of the highlighted change
  const [showCameras, setShowCameras] = useState(false);
  const [photoIndex, setPhotoIndex] = useState(null); // the frame the view sits in, or null
  const [arrived, setArrived] = useState(false); // the view has reached that frame: show the photo
  const [photoOpacity, setPhotoOpacity] = useState(1);
  const [chosenLook, setLook] = useState(null); // "points" | "surface", null: the best there is
  const [lookStatus, setLookStatus] = useState(null); // { surface, status: "loading" | "ready" | an error message } (RoomViewer)
  const [viewRequest, setViewRequest] = useState(null); // { kind: "overview" } for RoomViewer
  const [inside, setInside] = useState(false); // the view is down in the room (RoomViewer's onInside)
  const [twin, setTwin] = useState(null); // the twin comparison (backend twin/schema.py), once asked for
  const [twinError, setTwinError] = useState(null);
  const [twinState, setTwinState] = useState("after"); // Objects view: the room before or after
  const [twinVisible, setTwinVisible] = useState(() => new Set(TWIN_ORDER.filter((s) => s !== "unchanged"))); // changes first; unchanged on request
  const [twinSelected, setTwinSelected] = useState(null);
  const [tool, setTool] = useState("orbit"); // "orbit" | "walk" | "measure" (TOOLS)
  const [measure, setMeasure] = useState([]); // the picked points: [], [start] or [start, end]
  const [full, setFull] = useState(null); // the 3D view on the whole screen: null | "screen" (Fullscreen API) | "fill" (CSS)
  const held = useRef(new Set()); // the directions walked in right now; a ref: read every frame, never redraws
  const stage = useRef(null); // the box around the 3D view; the walking keys go to it
  const photosButton = useRef(null); // where the keyboard focus goes back to when a photo closes
  const photoBar = useRef(null);
  const describedId = useId();
  // The keys and the buttons that move the view (viewCommands.js): sent to the 3D view without
  // redrawing the page. `panDrag`: the Pan switch (ViewButtons). `missed`: Measure's pick found
  // no point under the crosshair.
  const commands = useRef(null);
  commands.current ??= createViewBus();
  const [panDrag, setPanDrag] = useState(false);
  const [missed, setMissed] = useState(false);

  // Names the person gave to objects (api/names.js), laid over what the server sent: `named` and
  // `namedTwin` are the model and the twin with those names in place, for the lists and the 3D labels.
  // useMemo: only make the copies again when the model or a name changes, not on every redraw.
  const [changeNames, renameChange] = useNames(`changes:${id}`);
  const [twinNames, renameTwin] = useNames(twin?.id && `twin:${twin.id}`);
  const named = useMemo(() => (model?.changes ? { ...model, changes: withNames(model.changes, changeNames) } : model), [model, changeNames]);
  const namedTwin = useMemo(() => (twin?.changes ? { ...twin, changes: withNames(twin.changes, twinNames) } : twin), [twin, twinNames]);
  // The hint under the 3D view that objects can be renamed is for someone who has not done it yet:
  // after the first rename it goes away, at once (the state) and on later visits (the setting).
  const [renamedOnce, setRenamedOnce] = useState(() => readSetting("roomreset.renamedOnce") === "1");
  const andRemember = (rename) => (index, name) => {
    rename(index, name);
    if (!name.trim()) return; // an empty name only brings the original back
    writeSetting("roomreset.renamedOnce", "1");
    setRenamedOnce(true);
  };

  // A single scan has one model, which RoomViewer draws as a pair's "before".
  const single = scan?.kind === "single";
  // Whether this single scan is in My scans. A scan recorded in this browser is (api/library.js
  // addScan); one opened by its link from another device can be added.
  const [saving, setSaving] = useState(null); // null | true (busy) | an Error
  const saved = single && saving === null && isSaved(scan.id);
  const save = () => {
    setSaving(true);
    saveScan(scan.id, { mode: scan.mode }).then(() => setSaving(null), setSaving);
  };
  const mode = single ? "before" : chosenMode;
  // How many changes the comparison found: the list's, once the model is in; until then the counts
  // the scan came with (library.js countChanges, or an example's).
  const changeCount = model?.changes ? model.changes.length : scan?.changes ? Object.values(scan.changes).reduce((sum, n) => sum + n, 0) : null;
  const modes = MODES.filter((m) => m.id !== "objects" || (scan?.before && scan?.after));
  // The Objects view draws the points of the room before or after, with the twin's boxes on top.
  const drawn = mode === "objects" ? twinState : mode;

  // Before and after can be drawn as points or as the surface mesh, when the scan has one (only
  // the built-in examples do). The coloured points are the default: the mesh smooths away thin
  // and small furniture (chair backs were 0% present in it against ~30% in the points), so the
  // surface (solid, walkable by tapping) is only an option to switch to. It is unpacked with
  // DecompressionStream (Safari 16.4+): without it, the option is not offered.
  const looks = mode === "changes" || mode === "objects" ? [] : [["points", t("viewer.look.points")], model?.surfaces?.[mode] && typeof DecompressionStream !== "undefined" && ["surface", t("viewer.look.surface")]].filter(Boolean);
  const has = (value) => looks.some(([v]) => v === value);
  const look = has(chosenLook) ? chosenLook : "points";
  // How the surface drawn now is coming along: null (not asked yet, or Points), "loading", "ready"
  // or what went wrong. An answer about another surface (the other tab's, a moment ago) does not
  // count. Until it is "ready" the view shows the points, so tapping to walk waits for it too.
  const surfaceNow = look === "surface" ? model?.surfaces?.[mode] : null;
  const surfaceStatus = surfaceNow && lookStatus?.surface === surfaceNow ? lookStatus.status : null;
  const walkable = surfaceStatus === "ready";

  const cameras = (drawn === "before" ? model?.cameras?.before : model?.cameras?.after) ?? [];
  const photo = photoIndex == null ? null : cameras[photoIndex] ?? null;
  const openPhoto = (i) => {
    setArrived(false);
    setPhotoIndex(i == null ? null : (i + cameras.length) % cameras.length);
  };
  // The keyboard focus follows a photo opening and closing: into its bar (the next-photo button),
  // and back to the Photos switch (or the view) when it closes, wherever it was opened from (a
  // camera picked with the mouse, the caption's button, the arrow keys).
  const photoOpen = photo != null;
  const wasOpen = useRef(false);
  useEffect(() => {
    if (photoOpen === wasOpen.current) return;
    const inStage = stage.current?.contains(document.activeElement) || document.activeElement === document.body;
    wasOpen.current = photoOpen;
    if (!inStage) return; // the person is elsewhere on the page (the change list): leave them there
    if (photoOpen) photoBar.current?.querySelector(".photo-next")?.focus({ preventScroll: true });
    else (photosButton.current ?? stage.current)?.focus({ preventScroll: true });
  }, [photoOpen]);

  // Another scan: start again from outside.
  useEffect(() => {
    setTool("orbit");
    setMeasure([]);
  }, [id]);

  function chooseTool(next) {
    held.current.clear();
    setMissed(false);
    // Walk starts down in the room; leaving it goes back above (RoomViewer's viewRequest).
    if (next === "walk") setViewRequest({ kind: "stand", at: performance.now() });
    else if (tool === "walk") setViewRequest({ kind: "overview", at: performance.now() });
    setTool(next);
    if (next === "walk") stage.current?.focus(); // so the keys walk at once, without a click on the view first
  }

  // Lengths: viewer units → metres (components/viewer/scale.js). Only an AR scan is in metres.
  const metres = single && scan.mode === "AR" && model?.view ? 1 / model.view.scale : null;
  const tools = TOOLS.filter((item) => item.id !== "measure" || metres);
  const span = measure.length === 2 ? distance(measure[0], measure[1]) : null; // in viewer units

  const walkKey = (event, down) => {
    const way = WALK_KEYS[event.code];
    if (tool !== "walk" || photo || !way || event.target !== event.currentTarget) return;
    if (down && event.shiftKey && event.code.startsWith("Arrow")) return; // Shift and an arrow turns (viewKey)
    event.preventDefault(); // the arrow keys would scroll the page
    if (down) held.current.add(way);
    else held.current.delete(way);
  };

  // The keys that move the view while it has the focus (viewCommands.js keyCommand), and the
  // buttons over it: one set of commands. The overview is a request of its own (Walk.jsx glides
  // there); the rest go to the 3D view (Momentum.jsx, Measure.jsx).
  const runCommand = (command) => {
    if (command.kind === "overview") setViewRequest({ kind: "overview", at: performance.now() });
    else commands.current.send(command);
  };
  const viewKey = (event) => {
    if (photo || !model || !webgl || event.target !== event.currentTarget) return;
    const command = keyCommand(event, tool);
    if (!command) return;
    event.preventDefault(); // the arrows, Home and + would scroll or zoom the page
    runCommand(command);
  };
  const pickCentre = () => {
    setMissed(false);
    runCommand(COMMANDS.pick);
  };

  // Full screen: the 3D view (the `stage` box, with its buttons and labels) gets the whole screen.
  // The Fullscreen API where the browser has it for any element; iPhone Safari has it only for
  // videos, so there the box is laid over the page with CSS instead (.is-fill in ScanViewer.css).
  // Either way the 3D canvas follows the box's size by itself (react-three-fiber measures it).
  function toggleFull() {
    const box = stage.current;
    if (full === "screen") return void (document.exitFullscreen ?? document.webkitExitFullscreen)?.call(document);
    if (full === "fill") return setFull(null);
    const request = box.requestFullscreen ?? box.webkitRequestFullscreen;
    if (!(document.fullscreenEnabled || document.webkitFullscreenEnabled) || !request) return setFull("fill");
    // The state follows the browser's "fullscreenchange" below (also when Esc leaves it).
    Promise.resolve(request.call(box)).catch(() => setFull("fill"));
  }
  useEffect(() => {
    const sync = () => {
      const now = document.fullscreenElement ?? document.webkitFullscreenElement;
      setFull((was) => (now && now === stage.current ? "screen" : was === "screen" ? null : was));
    };
    document.addEventListener("fullscreenchange", sync);
    document.addEventListener("webkitfullscreenchange", sync);
    return () => {
      document.removeEventListener("fullscreenchange", sync);
      document.removeEventListener("webkitfullscreenchange", sync);
    };
  }, []);
  // The CSS way: the page under it does not scroll, and Esc leaves it as it leaves real full
  // screen (unless a photo is open: then Esc closes the photo first, see below).
  useEffect(() => {
    if (full !== "fill") return;
    const root = document.documentElement;
    root.classList.add("viewer-filled");
    const onKey = (e) => e.key === "Escape" && photoIndex == null && setFull(null);
    window.addEventListener("keydown", onKey);
    return () => {
      root.classList.remove("viewer-filled");
      window.removeEventListener("keydown", onKey);
    };
  }, [full, photoIndex]);

  // A photo belongs to one of the two scans: leave it when switching between them.
  useEffect(() => setPhotoIndex(null), [drawn, id]);

  // The Objects view: start (or reuse) the twin comparison of the pair, then follow it until done.
  const before = scan?.before;
  const after = scan?.after;
  useEffect(() => {
    if (mode !== "objects" || !before || !after) return;
    let cancelled = false;
    let timer = null;
    const follow = (comparison) => {
      if (cancelled) return;
      setTwin(comparison);
      if (comparison.status === "processing") timer = setTimeout(() => getTwin(comparison.id).then(follow, fail), POLL_MS);
    };
    const fail = (err) => !cancelled && setTwinError(err);
    setTwinError(null);
    startTwin(before, after).then(follow, fail);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [mode, before, after]);
  useEffect(() => {
    if (photoIndex == null) return;
    const onKey = (e) => {
      if (e.target.classList?.contains("photo-number-input")) return; // typing a photo number: Escape only leaves the field (PhotoNumber)
      // The arrows move the 3D/photo slider (or the text cursor) when it has the focus, not the photo.
      if (e.target.closest?.("input, textarea, select")) return e.key === "Escape" && openPhoto(null);
      if (e.key === "Escape") openPhoto(null);
      if (e.key === "ArrowRight") openPhoto(photoIndex + 1);
      if (e.key === "ArrowLeft") openPhoto(photoIndex - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // Load the scan info, then (if it is ready) its 3D model. Runs again if the id in the URL changes.
  useEffect(() => {
    let cancelled = false; // ignore answers that arrive after the user navigated away
    setScan(null);
    setModel(null);
    setError(null);
    setModelError(null);
    setSelected(null);

    getScan(id)
      .then((s) => !cancelled && setScan(s))
      .catch((err) => !cancelled && setError(problem(err)));

    return () => {
      cancelled = true;
    };
  }, [id, attempt]);

  // A comparison that waited for its scans is listed under the server's id once it has started
  // (api/library.js pendingId): move to that link, which also works on other devices.
  useEffect(() => {
    if (scan && !scan.example && scan.id !== id) navigate(`/scans/${scan.id}`, { replace: true });
  }, [scan, id, navigate]);

  // While it is processing, ask again every few seconds: the progress moves, a single scan's
  // preview grows, and a comparison is started once both its scans are ready (getPairStatus).
  const processing = scan?.id === id && scan.status === "processing" && !scan.example;
  useEffect(() => {
    if (!processing) return;
    let cancelled = false;
    const timer = setInterval(() => {
      getScan(id)
        .then((s) => !cancelled && setScan(s))
        .catch(() => {}); // a missed answer: the next one may come
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [processing, id]);

  // The 3D model, once the scan is ready (when opened, or when the polling above sees it finish).
  const ready = scan?.id === id && scan.status === "ready";
  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    setModelError(null);
    getScanModel(id)
      .then((m) => !cancelled && setModel(m))
      .catch((err) => !cancelled && setModelError(problem(err)));
    return () => {
      cancelled = true;
    };
  }, [ready, id, attempt]);

  // For a screen reader: the moment a scan that was being built is ready (while it is built, the
  // step is said by ScanState; a failure by its alert).
  const [wasProcessing, setWasProcessing] = useState(false);
  useEffect(() => setWasProcessing(false), [id]); // first: another scan starts afresh
  useEffect(() => {
    if (processing) setWasProcessing(true);
  }, [processing]);
  const doneText = wasProcessing && ready ? t(single ? "viewer.done.single" : "viewer.done.pair") : "";

  // The page's title can be renamed for anything this browser keeps a name for: a saved scan, a
  // comparison in My scans, and the built-in examples (api/names.js). Not a scan only opened by
  // its link: it has no entry to keep the name in.
  const renamable = scan && (scan.example || (single ? isSaved(scan.id) : Boolean(findPair(scan.id))));
  function rename(name) {
    if (scan.example) {
      renameExample(scan.id, name);
      getScan(scan.id).then(setScan); // read it again: an empty name brings the original back
    } else if (single) {
      const entry = renameScan(scan.id, name);
      if (entry) setScan((s) => ({ ...s, name: scanName(entry) }));
    } else {
      const pair = renamePair(scan.id, name);
      if (pair) setScan((s) => ({ ...s, name: pair.name }));
    }
  }

  if (error) return <ScanUnavailable error={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!scan) {
    return (
      <>
        <h1 className="sr-only">{t("viewer.pageTitle.scan")}</h1>
        <p className="muted" role="status">
          {t("viewer.loadingScan")}
        </p>
      </>
    );
  }
  // What the 3D view shows, for a screen reader (the canvas itself is a picture without words).
  const shown = t(["before", "after", "changes"].includes(drawn) ? `viewer.shown.${drawn}` : "viewer.shown.room");
  const described = { name: scan.name, shown, look: t(walkable ? "viewer.view.solid" : "viewer.view.points"), loading: model ? "" : t("viewer.view.loading") };
  const viewText = !webgl
    ? "" // the view says it itself
    : `${t(single ? "viewer.view.single" : "viewer.view.pair", described)}${
        tool === "walk"
          ? t("viewer.view.walkKeys")
          : `${t("viewer.view.orbitKeys")}${tool === "measure" ? t("viewer.view.measureKeys") : ""}`
      }`;

  return (
    <div className="viewer-page">
      <div className="page-header">
        <div>
          <Link to="/scans" className="button secondary small back-button">
            <span aria-hidden="true">← </span>{t("nav.myScans")}
          </Link>
          {/* An empty name brings back an example's or a scan's own name; a comparison keeps its name. */}
          {renamable ? <ScanTitle name={scan.name} onRename={rename} hint={scan.example || single ? t("viewer.originalNameHint") : undefined} /> : <h1>{scan.name}</h1>}
        </div>
        <WarningBadge scan={scan} />
        <div className="header-corner">
          <ShareScan scan={scan} />
          <DownloadScan scan={scan} />
        </div>
      </div>

      <p className="sr-only" role="status">
        {doneText}
      </p>

      {/* Still being built, failed or in need of more footage: what is known so far. */}
      {scan.status !== "ready" && <ScanState scan={scan} />}

      {scan.status === "ready" && (
        <>
          <div className="viewer-controls">
          {!single && (
            <div className="mode-switch result-switch" role="tablist" aria-label={t("viewer.whatToShow")} onKeyDown={arrowKeys}>
              {/* Changes is what the comparison found, not one of its two inputs: it gets its own
                  look (App.css .mode-result), with how many changes there are. */}
              {modes.map((m) => {
                const result = m.id === "changes";
                const count = result ? changeCount : null;
                return (
                  <button
                    key={m.id}
                    className={[mode === m.id && "active", result && "mode-result"].filter(Boolean).join(" ")}
                    onClick={() => setMode(m.id)}
                    type="button"
                    role="tab"
                    id={`viewer-tab-${m.id}`}
                    aria-selected={mode === m.id}
                    aria-controls="viewer-panel"
                    tabIndex={mode === m.id ? 0 : -1} // tabs: one Tab stop (the chosen one), arrows for the rest
                    aria-label={count == null ? undefined : t("viewer.found", { label: t(m.labelKey), count })}
                  >
                    {t(m.labelKey)}
                    {count != null && (
                      <span className="mode-count" aria-hidden="true">
                        {count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
          {looks.length > 1 && webgl && (
            <div className="mode-switch look-switch" role="radiogroup" aria-label={t("viewer.howToDraw")} onKeyDown={arrowKeys}>
              {looks.map(([value, label]) => (
                <button key={value} type="button" className={look === value ? "active" : ""} onClick={() => setLook(value)} role="radio" aria-checked={look === value} tabIndex={look === value ? 0 : -1}>
                  {label}
                </button>
              ))}
            </div>
          )}
          {model && webgl && (
            <div className="mode-switch tool-switch" role="radiogroup" aria-label={t("viewer.lookCloser")} onKeyDown={arrowKeys}>
              {tools.map((item) => (
                <button key={item.id} type="button" role="radio" aria-checked={tool === item.id} tabIndex={tool === item.id ? 0 : -1} className={tool === item.id ? "active" : ""} onClick={() => chooseTool(item.id)}>
                  {t(item.labelKey)}
                </button>
              ))}
            </div>
          )}
          </div>

          {/* What the Before/After/Changes/Objects tabs switch: the 3D view and its side panel. */}
          <div
            className="viewer-layout"
            {...(!single && { id: "viewer-panel", role: "tabpanel", "aria-labelledby": `viewer-tab-${mode}` })}
          >
            {/* While a photo is open, the CSS gets its shape (--photo-aspect): on a phone the view
                takes that shape, so the photo fills it from edge to edge. */}
            <div className="viewer-stage">
            <div
              className={`viewer-canvas${photo ? " has-photo" : ""}${full ? " is-full" : ""}${full === "fill" ? " is-fill" : ""}`}
              style={photo ? { "--photo-aspect": photo.width / photo.height } : undefined}
              ref={stage}
              tabIndex={0}
              role="group"
              aria-label={t("viewer.stageLabel")}
              aria-describedby={viewText ? describedId : undefined}
              onKeyDown={(e) => {
                if (full) trapTab(e, stage.current); // on the whole screen, Tab stays in the view
                walkKey(e, true);
                viewKey(e);
              }}
              onKeyUp={(e) => walkKey(e, false)}
              onBlur={() => held.current.clear()}
            >
              {viewText && (
                <p id={describedId} className="sr-only">
                  {viewText}
                </p>
              )}
              {!webgl ? (
                <p className="viewer-loading" role="status">
                  {t("viewer.noWebgl")} {t(single ? "viewer.noWebgl.single" : "viewer.noWebgl.pair")}
                </p>
              ) : modelError ? (
                <div className="viewer-model-error">
                  <StateRoom kind="failed" />
                  <div>
                    <p className="error" role="alert">
                      {t.parts("viewer.modelError", { error: <span lang={modelError.lang}>{modelError.text}</span> })}
                    </p>
                    {modelError.hint && <p className="muted" lang={modelError.lang}>{modelError.hint}</p>}
                    <button type="button" className="button secondary small" onClick={() => setAttempt((n) => n + 1)}>
                      {t("common.retry")}
                    </button>
                  </div>
                </div>
              ) : model ? (
                <ErrorBoundary
                  key={id}
                  fallback={
                    <p className="viewer-loading" role="alert">
                      {t("viewer.drawError")} {single ? "" : `${t("viewer.drawError.listWorks")} `}{t("viewer.drawError.reload")}
                    </p>
                  }
                >
                <RoomViewer
                  model={named}
                  mode={drawn}
                  selected={mode === "objects" ? null : selected}
                  onSelect={mode === "objects" ? setTwinSelected : setSelected}
                  cameras={cameras}
                  showCameras={showCameras}
                  photo={photo}
                  onPickPhoto={openPhoto}
                  onPhotoArrive={() => setArrived(true)}
                  look={look}
                  onLookStatus={setLookStatus}
                  viewRequest={viewRequest}
                  onInside={setInside}
                  tool={tool}
                  held={held}
                  measure={measure}
                  onMeasure={(point) => {
                    setMissed(false);
                    setMeasure((points) => (points.length === 1 ? [points[0], point] : [point]));
                  }}
                  onMeasureMiss={() => setMissed(true)}
                  measureLabel={span == null ? null : formatLength(span, metres)}
                  commands={commands.current}
                  panDrag={panDrag && tool !== "walk"}
                >
                  {mode === "objects" && twin?.status === "ok" && model.view && (
                    <TwinLayer changes={namedTwin.changes} units={twin.units} view={model.view} state={twinState}
                      selected={twinSelected} onSelect={setTwinSelected} visible={twinVisible} />
                  )}
                </RoomViewer>
                </ErrorBoundary>
              ) : (
                <p className="viewer-loading" role="status">
                  {t("viewer.loadingModel")}
                </p>
              )}
              {/* Top right of the view: back above the room, the photos' cameras, full screen (before the photo
                  bar and the buttons at the bottom in the DOM: Tab goes from the top of the view down). Back
                  above: on the surface (a tap walks in) and whenever the view is down in the room,
                  also as points (after a tap on the surface, a photo, or zooming in). */}
              {model && webgl && (
                <div className="viewer-tools">
                  {(walkable || inside) && !photo && tool !== "walk" && (
                    <button type="button" className="overview-button" onClick={() => setViewRequest({ kind: "overview", at: performance.now() })}>
                      {t("viewer.overview")}
                    </button>
                  )}
                  {cameras.length > 0 && (
                    <button
                      ref={photosButton}
                      type="button"
                      className="viewer-tool photos-toggle"
                      aria-pressed={showCameras}
                      aria-label={t("viewer.photos.label", { count: cameras.length })}
                      title={t(showCameras ? "viewer.photos.hide" : "viewer.photos.show", { count: cameras.length })}
                      onClick={() => setShowCameras((on) => !on)}
                    >
                      <CameraIcon on={showCameras} />
                      <span aria-hidden="true">{cameras.length}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className="viewer-tool"
                    aria-label={t(full ? "viewer.full.exit" : "viewer.full.enter")}
                    title={t(full ? "viewer.full.exitEsc" : "viewer.full.enter")}
                    onClick={toggleFull}
                  >
                    <FullScreenIcon exit={Boolean(full)} />
                  </button>
                </div>
              )}
              {photo && (
                <>
                  <img
                    key={photo.url}
                    className={`viewer-photo${arrived ? " shown" : ""}`}
                    src={photo.url}
                    alt={t("viewer.photo.alt", { number: photoIndex + 1, count: cameras.length })}
                    style={{ opacity: arrived ? photoOpacity : 0 }}
                  />
                  <div className="photo-bar" ref={photoBar} role="group" aria-label={t("viewer.photo.bar")}>
                    <button onClick={() => openPhoto(photoIndex - 1)} aria-label={t("viewer.photo.previous")}>‹</button>
                    <PhotoNumber index={photoIndex} count={cameras.length} onJump={openPhoto} />
                    <button className="photo-next" onClick={() => openPhoto(photoIndex + 1)} aria-label={t("viewer.photo.next")}>›</button>
                    <label className="photo-blend">
                      3D
                      <input
                        type="range"
                        min="0"
                        max="1"
                        step="0.01"
                        value={photoOpacity}
                        onChange={(e) => setPhotoOpacity(Number(e.target.value))}
                        aria-label={t("viewer.photo.blend")}
                        aria-valuetext={t("viewer.photo.blendValue", { percent: Math.round(photoOpacity * 100) })}
                      />
                      {t("viewer.photo.photo")}
                    </label>
                    <button onClick={() => openPhoto(null)}>{t("viewer.photo.back")}</button>
                  </div>
                </>
              )}
              {surfaceStatus && surfaceStatus !== "ready" && (
                <p className="look-status" role="status">{surfaceStatus === "loading" ? t("viewer.surface.loading") : t("viewer.surface.failed", { reason: surfaceStatus })}</p>
              )}
              {tool === "walk" && !photo && model && <WalkPad held={held} onCommand={runCommand} />}
              {tool !== "walk" && !photo && model && webgl && <ViewButtons onCommand={runCommand} panDrag={panDrag} onPanDrag={setPanDrag} />}
              {/* Measure without a pointer: Enter (or the button under the view) picks the point under this. */}
              {tool === "measure" && !photo && model && webgl && <span className="measure-crosshair" aria-hidden="true" />}
              {/* The cameras are picked with a pointer; the keyboard opens the first photo here, then
                  walks through them with the photo bar's buttons or the arrow keys. */}
              {showCameras && cameras.length > 0 && !photo && model && webgl && (
                <p className="viewer-caption">
                  {t("viewer.photos.caption")}{" "}
                  <button type="button" className="link-button" onClick={() => openPhoto(0)}>
                    {t("viewer.photos.open")}
                  </button>
                </p>
              )}
              {/* How the tool works is written under the view (ToolNotes); only tapping to walk, which
                  a surface adds to Orbit, is said here. */}
              {!photo && walkable && tool === "orbit" && <p className="viewer-help">{t("viewer.tapToWalk")}</p>}
            </div>
            {model && webgl && !photo && (
              <ToolNotes tool={tool} metres={metres} span={span} measuring={measure.length === 1} missed={missed} onPick={pickCentre} onClear={() => (setMissed(false), setMeasure([]))} />
            )}
            {/* The open photo's neighbours, small, to jump to one by looking. Under the view, not
                over the photo (so not there in full screen, which shows the view alone). */}
            {photo && cameras.length > 1 && <PhotoStrip cameras={cameras} index={photoIndex} onOpen={openPhoto} />}
            {/* Renaming an object only shows once one is selected, so say that it can be done
                (until the person has renamed one: `renamedOnce`). */}
            {model && !single && !renamedOnce && (mode === "objects" ? namedTwin?.changes?.length > 0 : named.changes.length > 0) && (
              <p className="muted rename-hint">
                <span className="for-mouse">{t("viewer.renameHint.mouse")}</span>
                <span className="for-touch">{t("viewer.renameHint.touch")}</span>{" "}
                {t("viewer.renameHint.kept")}
              </p>
            )}
            </div>

            {single ? (
              // Nothing to list for one scan: what it holds, and comparing it with an earlier one.
              <aside className="viewer-sidebar">
                <h2>{t("viewer.single.title")}</h2>
                <p className="muted">
                  {scan.mode && t("viewer.single.mode", { mode: scan.mode })}
                  {t("viewer.single.points", { points: scan.model.points.toLocaleString(numberLocale), registered: scan.model.registered, frames: scan.model.frames })}
                </p>
                {/* A scan opened by its link (another device) is not in My scans here. */}
                {!saved && (
                  <p>
                    <button className="button secondary" onClick={save} disabled={saving === true}>
                      {saving === true ? t("viewer.single.adding") : t("viewer.single.add")}
                    </button>
                    {saving instanceof Error && <span className="error"> {saving.message}</span>}
                  </p>
                )}
                <ComparePicker after={scan.id} afterFields={{ mode: scan.mode }} />
              </aside>
            ) : mode === "objects" ? (
              <aside className="viewer-sidebar">
                <div className="sidebar-head">
                  <h2>{t("viewer.mode.objects")}</h2>
                </div>
                <TwinPanel twin={namedTwin} onRename={andRemember(renameTwin)} error={twinError} state={twinState} onState={setTwinState}
                  visible={twinVisible} onVisible={setTwinVisible} selected={twinSelected} onSelect={setTwinSelected} />
              </aside>
            ) : (
              <aside className="viewer-sidebar">
                <div className="sidebar-head">
                  <h2>{t("viewer.mode.changes")}</h2>
                </div>
                {!model && modelError && <p className="muted">{t("viewer.changesNeedModel")}</p>}
                {model && (
                  <ChangeList
                    metric={model.metric !== false}
                    changes={named.changes}
                    onRename={andRemember(renameChange)}
                    selected={selected}
                    onSelect={(i) => {
                      setSelected(i);
                      if (i !== null) setMode("changes"); // markers only show in the changes view
                    }}
                  />
                )}
              </aside>
            )}
          </div>
        </>
      )}

      {/* Any of your scans can be deleted (also one that failed or is opened by its link), a
          comparison in My scans removed from it, and so can a built-in example that is still listed. */}
      {(scan.example ? isExampleListed(scan.id) : single || findPair(scan.id)) && (
        <DeleteScan scan={scan} className="viewer-delete" wordy onDeleted={() => navigate("/scans")} />
      )}
    </div>
  );
}

// The four walking buttons over the 3D view, for a finger or a mouse: walking lasts as long as
// one is held. They write to the same `held` set as the keys (see WALK_KEYS). Beside "forward",
// turn left and right: a tap each, the same commands as Q and E (viewCommands.js), so looking
// around needs no dragging.
const PAD = [
  ["forward", "▲", "viewer.walk.forward"],
  ["left", "◀", "viewer.walk.left"],
  ["back", "▼", "viewer.walk.back"],
  ["right", "▶", "viewer.walk.right"],
];

function WalkPad({ held, onCommand }) {
  const t = useT();
  return (
    <div className="walk-pad">
      {PAD.map(([way, arrow, labelKey]) => {
        const label = t(labelKey);
        const start = (event) => {
          event.preventDefault(); // no text selection or focus change while holding
          held.current.add(way);
        };
        const stop = () => held.current.delete(way);
        const button = (
          <button
            key={way}
            type="button"
            className={`walk-${way}`}
            aria-label={label}
            onPointerDown={start}
            onPointerUp={stop}
            onPointerLeave={stop}
            onPointerCancel={stop}
            // Enter or Space on the focused button: held like a finger would hold it
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && start(e)}
            onKeyUp={stop}
            onBlur={stop}
            onContextMenu={(e) => e.preventDefault()} // a long press on a phone
          >
            {arrow}
          </button>
        );
        // In the order they are seen: turn left, forward, turn right, then the bottom row.
        if (way !== "forward") return button;
        return [
          <button key="turn-left" type="button" className="walk-turn-left" aria-label={t("viewer.turnLeft")} title={t("viewer.turnLeft")} onClick={() => onCommand(COMMANDS.turnLeft)}>
            <TurnLeftIcon />
          </button>,
          button,
          <button key="turn-right" type="button" className="walk-turn-right" aria-label={t("viewer.turnRight")} title={t("viewer.turnRight")} onClick={() => onCommand(COMMANDS.turnRight)}>
            <TurnRightIcon />
          </button>,
        ];
      })}
    </div>
  );
}

// "12 / 96" in the photo bar. The 12 is a field: type a photo's number and press Enter (or leave
// the field) to go straight to it; Escape leaves the number as it was.
function PhotoNumber({ index, count, onJump }) {
  const t = useT();
  const [draft, setDraft] = useState(null); // what is being typed; null: show the open photo's number
  const cancelled = useRef(false); // Escape was pressed: leaving the field must not jump
  const leave = () => {
    const number = Number.parseInt(draft, 10);
    // Out of range goes to the nearest photo: 0 to the first, 999 to the last.
    const target = Math.min(count, Math.max(1, number)) - 1;
    if (!cancelled.current && Number.isFinite(number) && target !== index) onJump(target);
    cancelled.current = false;
    setDraft(null);
  };
  return (
    // A form, so Enter (and "Go" on a phone's keyboard) works: it leaves the field, which jumps.
    <form className="photo-name" onSubmit={(e) => (e.preventDefault(), e.currentTarget.querySelector("input").blur())}>
      <input
        className="photo-number-input"
        inputMode="numeric" // a phone shows its number keys
        value={draft ?? index + 1}
        onChange={(e) => setDraft(e.target.value.replace(/\D/g, "").slice(0, 4))} // digits only
        onFocus={(e) => e.target.select()} // typing replaces the number
        onBlur={leave}
        onKeyDown={(e) => e.key === "Escape" && ((cancelled.current = true), e.target.blur())}
        aria-label={t("viewer.photoNumber.label", { count })}
        title={t("viewer.photoNumber.title")}
        enterKeyHint="go"
        autoComplete="off"
      />
      {" "}/ {count}
    </form>
  );
}

// The Photos switch's icon, drawn like the header's icons (ThemeToggle, DownloadScan). While the
// photos show, the lens is filled in.
function CameraIcon({ on }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3.5 8.5a2 2 0 0 1 2-2h2.2l1.6-2.2h5.4l1.6 2.2h2.2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" />
      {/* the lens fills in (fill-opacity, so it can fade: motion.css) */}
      <circle cx="12" cy="13" r="3.6" fill="currentColor" fillOpacity={on ? 1 : 0} />
    </svg>
  );
}

// Full screen: four corners pointing out; on full screen, pointing in.
function FullScreenIcon({ exit }) {
  const swapped = useChanged(exit);
  return (
    <svg key={String(exit)} className={swapped ? "swap-in" : undefined} width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={exit ? "M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" : "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"} />
    </svg>
  );
}

// Under the 3D view: how the chosen tool works, and for Measure the length and where it comes from.
// The keys (viewCommands.js keyCommand) are written out here and in the view's description.
function ToolNotes({ tool, metres, span, measuring, missed, onPick, onClear }) {
  const t = useT();
  const orbitKeys = (
    <p className="tool-keys muted">
      {t("viewer.keys.intro")} <kbd>←</kbd> <kbd>→</kbd> {t("viewer.keys.turn")}, <kbd>↑</kbd> <kbd>↓</kbd> {t("viewer.keys.tilt")}, <kbd>+</kbd> <kbd>−</kbd> {t("viewer.keys.zoom")}, <kbd>Shift</kbd> + {t("viewer.keys.arrowsPan")}, <kbd>{t("viewer.keys.home")}</kbd> {t("viewer.keys.overview")}
      {tool === "measure" && <>, <kbd>Enter</kbd> {t("viewer.keys.pick")}</>}.
    </p>
  );
  if (tool === "orbit") {
    return (
      <div className="tool-notes">
        <p>
          <span className="for-mouse">{t("viewer.orbit.mouse")}</span>
          <span className="for-touch">{t("viewer.orbit.touch")}</span>
        </p>
        {orbitKeys}
      </div>
    );
  }
  if (tool === "walk") {
    return (
      <div className="tool-notes">
        <p>{t("viewer.walk.help")}</p>
        <p className="tool-keys muted">
          {t("viewer.keys.intro")} <kbd>W</kbd> <kbd>A</kbd> <kbd>S</kbd> <kbd>D</kbd> {t("viewer.keys.orArrowsWalk")}, <kbd>Q</kbd> <kbd>E</kbd> {t("viewer.keys.or")} <kbd>Shift</kbd> + <kbd>←</kbd> <kbd>→</kbd> {t("viewer.keys.turn")}, <kbd>Shift</kbd> + <kbd>↑</kbd> <kbd>↓</kbd> {t("viewer.keys.lookUpDown")}.
        </p>
      </div>
    );
  }
  return (
    <div className="tool-notes">
      {/* role="status": a screen reader says the length when it appears */}
      <p role="status">
        {missed && t("viewer.measure.missed")}
        {span != null ? (
          <>
            {t("viewer.measure.length")} <strong>{formatLength(span, metres)}</strong>{" "}
            <button type="button" className="link-button" onClick={onClear}>
              {t("viewer.measure.clear")}
            </button>
          </>
        ) : measuring ? (
          t("viewer.measure.pickEnd")
        ) : (
          <>
            <span className="for-mouse">{t("viewer.measure.mouse")}</span>
            <span className="for-touch">{t("viewer.measure.touch")}</span>
          </>
        )}
      </p>
      <p>
        <button type="button" className="button secondary small" onClick={onPick}>
          {t(measuring ? "viewer.measure.pickEndButton" : span != null ? "viewer.measure.again" : "viewer.measure.pickStart")}
        </button>
      </p>
      {orbitKeys}
      <p className="muted">{t("viewer.measure.metres")}</p>
    </div>
  );
}
