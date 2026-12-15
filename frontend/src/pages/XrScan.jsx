import { useEffect, useId, useRef, useState } from "react";
import { touchScan } from "../api/library";
import { getScan } from "../api/live";
import { createXrScan, getXrInfo, processXrScan, sendXrMap, sendXrSession, uploadXrFrame } from "../api/xr";
import { createCapture } from "../components/xr/capture";
import Minimap from "../components/xr/Minimap";
import ArHelp from "../components/help/ArHelp";
import HintPill from "../components/scan/HintPill";
import ScanHud from "../components/scan/ScanHud";
import { createPointsLayer } from "../components/xr/pointsLayer";
import { encodeJpeg, startXrSession, xrSupported } from "../components/xr/xrSession";
import { ResultPanel, SavedLine, SavedStatus, useAutoSave, usePollScan } from "../components/ScanResult";
import { arError } from "../utils/device";
import { translate, useLocale, useT } from "../i18n";
import { useInertOutside, useKeepFocus } from "../utils/focus";
import { notifyScanDone, prepareNotifications } from "../utils/sound";
import "./LiveScan.css";

// XR scan (experimental): the phone tracks itself with WebXR, picks keyframes by where it is and
// what it looks at, and guides the person with a map of the room, all on the phone. Keyframes go
// to the server with their pose, lens and depth over plain HTTP, and with depth also depth-only
// frames between them (capture.js); the server only reconstructs (backend/reconstruction/xr/).
// The best of the ways on the New scan page (pages/Scan.jsx).
//
// Phases:
//   "idle"       → explanation and a start button
//   "starting"   → creating the scan, asking for the AR session
//   "scanning"   → in AR: map, instructions, keyframes uploading in the background
//   "uploading"  → AR closed, the last keyframes still uploading
//   "processing" → reconstruction on the server (we poll the scan)
//   "done"       → ok, incomplete or failed (see `scan`)
//   "error"      → something broke; `error` says what

// What an AR scan is saved with in My scans (api/library.js addScan): "AR scan · 8 Dec, 14:32".
const AR_ENTRY = { mode: "AR" };
const UI_INTERVAL_MS = 250; // React state from the frame loop at most 4 times a second
const POINTS_INTERVAL_MS = 300; // the overlay's points re-uploaded to the GPU at most this often
const MAX_UPLOADS = 2; // frames uploading at once
const MAX_WAITING_FOR_DEPTH_FRAME = 2; // more frames waiting to upload than this: depth-only frames are refused (keyframes come first)
const MIN_FRAMES = 15; // the server's XrOptions.min_frames: fewer frames that arrive give "too few frames"
const DEBUG = new URLSearchParams(window.location.search).has("debug"); // ?debug=1: a line of numbers over the camera
const OCCLUSION = new URLSearchParams(window.location.search).get("occlusion") !== "0"; // ?occlusion=0: every dot drawn, also those behind things

// Part of the New scan page (pages/Scan.jsx); `onBusy(true)` while a scan is under way.
// `support`: what the page found out about AR here (utils/device.js arSupport), { ok, why, depth }.
export default function XrScan({ onBusy, support = null } = {}) {
  const t = useT();
  const [asked, setSupported] = useState(null); // only asked here when the page did not say
  const supported = support ? support.ok : asked;
  const whyNotId = useId();
  const [phase, setPhase] = useState("idle");
  const [error, setError] = useState(null);
  const [scanId, setScanId] = useState(null);
  const [hint, setHint] = useState(null);
  const [view, setView] = useState(null); // { snapshot, pose } for the minimap
  const [stats, setStats] = useState({ kept: 0, uploaded: 0, uploadedDepth: 0, failed: 0, pending: 0, depth: false, uploadError: null });
  const [scan, setScan] = useState(null);
  const [info, setInfo] = useState(null);
  const [flash, setFlash] = useState(0); // bumps on every keyframe, as the Live scan's kept frames
  const [kept, keep, clearKept] = useAutoSave(); // its entry in My scans, from the moment the server created it

  const overlay = useRef(null);
  const xr = useRef(null);
  const capture = useRef(null);
  const layer = useRef(null);
  const uploads = useRef(null);
  const idRef = useRef(null);
  const lastUi = useRef(0);
  const lastPoints = useRef(0);
  const fps = useRef({ since: 0, frames: 0, value: 0 });
  const startedAt = useRef(0);
  const aborted = useRef(false); // the session ends without processing (error, page left)

  const busy = ["starting", "scanning", "uploading", "processing"].includes(phase);
  useEffect(() => {
    onBusy?.(busy);
  }, [busy, onBusy]);
  useEffect(() => () => onBusy?.(false), [onBusy]);

  useEffect(() => {
    if (!support) xrSupported().then(setSupported); // opened on its own, without the page's answer
    return () => {
      aborted.current = true;
      xr.current?.end();
    };
  }, []);

  function fail(err) {
    aborted.current = true;
    xr.current?.end();
    setError({ message: err.message ?? String(err), hint: err.hint, lang: err.lang });
    setPhase("error");
  }

  async function start() {
    prepareNotifications();
    setPhase("starting");
    setError(null);
    setScan(null);
    setInfo(null);
    setHint(null);
    setView(null);
    aborted.current = false;
    capture.current = null;
    clearKept();
    try {
      // The AR session first: the browser only allows it right after the tap.
      xr.current = await startXrSession({ overlay: overlay.current, onFrame, onEnd: finishUploads }).catch((err) => {
        throw arError(err); // refused or not supported, in words
      });
      layer.current = createPointsLayer(xr.current.gl, { occlusion: OCCLUSION ? {} : false });
      const created = await createXrScan();
      const { id } = created;
      keep(created, AR_ENTRY); // in My scans at once: a page closed mid-scan still leaves it listed
      idRef.current = id;
      setScanId(id);
      uploads.current = { queue: [], active: 0, uploaded: 0, uploadedDepth: 0, refusedDepth: 0, failed: 0, error: null, idle: null };
      capture.current = createCapture({ onKeyframe: enqueue }); // frames count from here
      startedAt.current = performance.now();
      setStats((s) => ({ ...s, kept: 0, uploaded: 0, uploadedDepth: 0, failed: 0, pending: 0, depth: xr.current.depthEnabled, uploadError: null }));
      setPhase("scanning");
    } catch (err) {
      fail(err);
    }
  }

  // Every WebXR frame: the phone's own work (capture.js), the points over the camera, and now
  // and then the React state for the map and the instruction.
  function onFrame(frame) {
    const cap = capture.current;
    if (!cap) return; // the scan is still being created
    const f = fps.current;
    f.frames++;
    if (frame.time - f.since >= 1000) {
      f.value = Math.round((1000 * f.frames) / (frame.time - f.since));
      f.since = frame.time;
      f.frames = 0;
    }
    const next = cap.frame(frame);
    const now = performance.now();
    if (frame.matrix && layer.current) {
      if (cap.map.version !== layer.current.version && now - lastPoints.current >= POINTS_INTERVAL_MS) {
        lastPoints.current = now;
        layer.current.update(cap.map.points());
      }
      // Dots behind real things are hidden with this frame's depth (pointsLayer.js, occlusion.js);
      // the draw's own cost goes into the timings the server gets.
      const t0 = performance.now();
      f.occluding = layer.current.draw(frame.projection, frame.viewMatrix, frame.depth);
      cap.record("dots", performance.now() - t0);
    }
    if (now - lastUi.current < UI_INTERVAL_MS) return;
    lastUi.current = now;
    setHint((old) => (old?.code === next?.code ? old : next));
    if (cap.pose) setView({ snapshot: cap.map.snapshot(), pose: cap.pose });
    const u = uploads.current;
    const counts = cap.counts();
    setStats((s) => ({ ...s, kept: counts.kept, depthFrames: counts.depth_frames, uploaded: u.uploaded, uploadedDepth: u.uploadedDepth, refusedDepth: u.refusedDepth, failed: u.failed, pending: u.queue.length + u.active, uploadError: u.error, fps: f.value, points: layer.current?.count ?? 0, occluding: Boolean(f.occluding) }));
  }

  // Frames are encoded and uploaded in the background, a few at a time, in order. A depth-only
  // frame is an extra: refused (false) while the uploads are behind, so a slow connection does not
  // pile up camera images in memory or delay the keyframes.
  function enqueue(frame) {
    const u = uploads.current;
    if (!frame.depthFrame) setFlash((n) => n + 1); // a keyframe: the flash (ScanHud.jsx); depth-only frames are too many to show
    if (frame.depthFrame && u.queue.length > MAX_WAITING_FOR_DEPTH_FRAME) {
      u.refusedDepth++;
      return false;
    }
    u.queue.push(frame);
    pump();
    return true;
  }

  function pump() {
    const u = uploads.current;
    while (u.active < MAX_UPLOADS && u.queue.length) {
      const keyframe = u.queue.shift();
      u.active++;
      upload(keyframe).finally(() => {
        u.active--;
        if (!u.active && !u.queue.length) u.idle?.();
        pump();
      });
    }
  }

  async function upload({ image, depth, meta, quality, depthFrame }) {
    const u = uploads.current;
    try {
      await uploadXrFrame(idRef.current, await encodeJpeg(image, quality), meta, depth?.data ?? null);
      u.uploaded++;
      if (depthFrame) u.uploadedDepth++;
      touchScan(idRef.current); // My scans lists it "In progress" while frames go up
    } catch (err) {
      u.failed++;
      u.error = err.message ?? String(err); // shown over the camera: the console is out of reach on a phone
      console.warn("frame upload failed", err);
    }
  }

  function finish() {
    xr.current?.end(); // onEnd → finishUploads
  }

  // The AR session ended (Finish, or the phone's back button): wait for the uploads, report what
  // the phone measured, and start the reconstruction.
  async function finishUploads() {
    if (aborted.current) return;
    if (!capture.current) return fail(new Error(translate("recording.xr.closedEarly")));
    setPhase("uploading");
    const u = uploads.current;
    if (u.active || u.queue.length) await new Promise((resolve) => (u.idle = resolve));
    const cap = capture.current;
    const coverage = cap.map.coverage();
    if (!u.uploaded && u.failed) {
      return fail(Object.assign(new Error(translate("recording.xr.noneArrived", { count: u.failed, error: u.error })), { hint: translate("recording.checkConnection") }));
    }
    try {
      await sendXrSession(idRef.current, {
        device: navigator.userAgent,
        depth: Boolean(xr.current?.depthEnabled),
        planes: Boolean(xr.current?.planesEnabled),
        seconds: Math.round((performance.now() - startedAt.current) / 100) / 10,
        ...cap.counts(),
        uploaded: u.uploaded,
        uploaded_depth_frames: u.uploadedDepth,
        refused_depth_frames: u.refusedDepth,
        failed: u.failed,
        coverage: { mode: coverage.mode, filmed: coverage.filmed, total: coverage.total, complete: coverage.complete },
        timings_ms: cap.timings(),
      });
      // Helps the server clean the model; the scan is processed without it if it does not arrive.
      await sendXrMap(idRef.current, cap.map.export()).catch((err) => console.warn("room map upload failed", err));
      const scan = await processXrScan(idRef.current);
      setScan(scan); // in My scans since it was created; the result panel renames it
      setPhase("processing");
    } catch (err) {
      fail(err);
    }
  }

  // Poll the scan while it is processing, as the Live and Upload modes.
  usePollScan(scanId, phase === "processing", {
    onScan: setScan,
    onFinished: (latest) => {
      setPhase("done");
      notifyScanDone({ ok: latest.status !== "failed" });
      if (latest.status === "ok") getXrInfo(latest.id).then(setInfo).catch(() => {});
    },
    onError: fail,
  });

  // /scan?mode=xr&scan=<id> opens the result of an existing XR scan.
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("scan");
    if (!id) return;
    idRef.current = id;
    setScanId(id);
    getScan(id)
      .then((s) => {
        setScan(s); // listed if this browser made it; else the result panel offers to add it
        setPhase(s.status === "processing" ? "processing" : "done");
        if (s.status === "ok") getXrInfo(id).then(setInfo).catch(() => {});
      })
      .catch(fail);
  }, []);

  const coverage = view?.snapshot.coverage;
  const scanning = phase === "scanning";
  // The button pressed (Start, Finish, Try again) is gone after each phase: the keyboard focus goes
  // to what took its place (Finish while scanning, else the panel below).
  const panel = useRef(null);
  const finishButton = useRef(null);
  useKeepFocus(scanning ? finishButton : panel, phase);
  const inAr = scanning || phase === "starting";
  useInertOutside(overlay, inAr); // the page under the AR view is out of reach, also for a screen reader

  return (
    <div className="live xr">
      {scanId && (
        <a className="muted live-scan-id" href={`/scan?mode=xr&scan=${scanId}`} title={scanId}>
          {t("recording.scanLink", { id: scanId.slice(0, 8) })}
        </a>
      )}

      {phase === "idle" && (
        <div className="live-intro">
          {/* The rest (what the dots, the map and the instructions mean) is behind the "?". */}
          <div className="help-row">
            <p className="muted">{t("recording.xr.intro")}</p>
            <ArHelp />
          </div>
          {/* Not an alert: it is there whenever AR is chosen on a device without it, and its
              radio already says so ("Needs an AR phone"); Start, disabled, is described by it. */}
          {supported === false && (
            <p className="error" id={whyNotId}>
              {support?.why ?? t("recording.xr.unsupported")} {t("recording.xr.otherModes")}
            </p>
          )}
          <button className="button scan-start" onClick={start} disabled={supported === false} aria-describedby={supported === false ? whyNotId : undefined}>
            {t("recording.xr.start")}
          </button>
        </div>
      )}
      {phase === "starting" && (
        <p className="muted" role="status">
          {t("recording.xr.startingAr")}
        </p>
      )}
      <SavedStatus kept={kept} />
      {phase === "error" && kept && !kept.stored && <SavedLine kept={kept} />}

      {/* Shown over the camera during the AR session (WebXR dom-overlay). */}
      <div ref={overlay} className={`scan-overlay ${inAr ? "active" : ""}`}>
        {/* the page's own heading is out of reach under it (inert): the view's, for a screen reader */}
        {inAr && <h1 className="sr-only">{t("recording.xr.heading")}</h1>}
        {phase === "starting" && <HintPill className="scan-starting">{t("recording.starting")}</HintPill>}
        {scanning && (
          <ScanHud
            stats={[
              // after MIN_FRAMES: keyframes and the depth-only frames between them, in one chip
              { key: "frames", text: stats.uploaded < MIN_FRAMES ? t("recording.xr.framesOf", { count: stats.uploaded, min: MIN_FRAMES }) : t(stats.uploadedDepth > 0 ? "recording.xr.keyframesDepth" : "recording.xr.keyframes", { count: stats.uploaded - stats.uploadedDepth, depth: stats.uploadedDepth }) },
              ...(coverage ? [{ key: "coverage", text: t(coverage.mode === "walls" ? "recording.xr.walls" : "recording.hud.sides", { filmed: coverage.filmed, total: coverage.total }), tone: coverage.complete ? "ok" : undefined }] : []),
              ...(stats.depth ? [] : [{ key: "depth", text: t("recording.xr.noDepth") }]),
              ...(stats.pending > 0 ? [{ key: "pending", text: t("recording.xr.pending", { count: stats.pending }) }] : []),
              ...(stats.failed > 0 ? [{ key: "failed", text: t("recording.xr.failed", { count: stats.failed }), tone: "warn" }] : []),
            ]}
            recording
            // contained: only the dom-overlay element is shown over the camera, not the top layer
            help={<ArHelp tone="dark" contained className="scan-help" />}
            alert={stats.uploadError && t("recording.xr.uploadFailed", { error: stats.uploadError })}
            hint={hint}
            flash={flash}
            map={view && <Minimap snapshot={view.snapshot} pose={view.pose} target={hint?.wall ?? hint?.sector} />}
            finish={{ label: coverage?.complete ? t("recording.finish") : t("recording.finishAnyway"), onClick: finish, ref: finishButton, ready: Boolean(coverage?.complete) }}
            debug={
              DEBUG && (
                <>
                  {stats.fps} fps · kept {stats.kept} + {stats.depthFrames ?? 0} depth · sent {stats.uploaded} ({stats.uploadedDepth} depth, {stats.refusedDepth ?? 0} refused) · failed {stats.failed} · {stats.depth ? "depth" : "no depth"} · {stats.points} dots{stats.occluding ? " (occluded)" : ""} · {coverage?.mode ?? "-"} · hint:{" "}
                  {hint?.code ?? "-"}
                </>
              )
            }
          />
        )}
      </div>

      {phase === "uploading" && (
        <div className="live-panel" ref={panel} tabIndex={-1}>
          <div className="live-status" role="status">
            <span className="spinner" aria-hidden="true" />
            <span>{t("recording.xr.sending")}</span>
          </div>
        </div>
      )}

      {(phase === "processing" || phase === "done") && (
        <>
          <ResultPanel ref={panel} phase={phase} scan={scan} entry={AR_ENTRY} onScanMore={null} onRestart={start} />
          {info && <ModelInfo info={info} />}
        </>
      )}

      {phase === "error" && (
        <div className="live-panel" ref={panel} tabIndex={-1}>
          <p className="error" role="alert" lang={error?.lang}>{error?.message}</p>
          {error?.hint && <p className="muted" lang={error.lang}>{error.hint}</p>}
          <button className="button" onClick={start}>
            {t("common.retry")}
          </button>
        </div>
      )}
    </div>
  );
}

// What the server says about the model: its real size (WebXR is in metres) and how much of the room it covers.
function ModelInfo({ info }) {
  const t = useT();
  const locale = useLocale();
  const [x, y, z] = info.extent ?? [];
  const room = info.room;
  return (
    <div className="live-panel xr-info">
      {x != null && (
        <p>
          <strong>{t("recording.xr.measured")}</strong> {t("recording.xr.size", { x: x.toFixed(1), z: z.toFixed(1), y: y.toFixed(1) })}
        </p>
      )}
      {room?.coverage != null && (
        <p>
          {t(room.source === "planes" ? "recording.xr.coveragePlanes" : "recording.xr.coverage", { percent: Math.round(100 * room.coverage) })}
          {room.removed > 0 && ` ${t("recording.xr.removed", { count: room.removed.toLocaleString(locale) })}`}
        </p>
      )}
      {info.num_blurry > 0 && <p className="muted">{t(info.num_blurry === 1 ? "recording.xr.blurry.one" : "recording.xr.blurry.other", { count: info.num_blurry })}</p>}
    </div>
  );
}
