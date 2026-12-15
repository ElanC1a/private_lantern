import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { touchScan } from "../api/library";
import { createScan, getScan, openLiveSession, processScan } from "../api/live";
import LiveHelp from "../components/help/LiveHelp";
import LiveMinimap from "../components/live/LiveMinimap";
import HintPill from "../components/scan/HintPill";
import ScanHud from "../components/scan/ScanHud";
import { createFrameGate } from "../components/live/frameGate";
import { createMotion } from "../components/live/motion";
import { ResultPanel, SavedLine, SavedStatus, useAutoSave, usePollScan } from "../components/ScanResult";
import { cameraError, hasWebGL } from "../utils/device";
import { SERVER_LANGUAGE, translate, useT } from "../i18n";
import ErrorBoundary from "../components/ErrorBoundary";
import { trapTab, useInertOutside, useKeepFocus } from "../utils/focus";
import { notifyScanDone, prepareNotifications } from "../utils/sound";
import "./LiveScan.css";

// What a Live scan is saved with in My scans (api/library.js addScan): "Live scan · 8 Dec, 14:32".
const LIVE_ENTRY = { mode: "Live" };

// three.js is big: only load the overlay once there is structure to draw.
const StructureOverlay = lazy(() => import("../components/live/StructureOverlay"));

const CHECK_INTERVAL_MS = 125; // the phone judges ~8 frames/s and sends only the good ones (frameGate.js)
const SECTORS = 12; // filmed directions, 30° each, as the live service
const MAX_IN_FLIGHT = 3; // frames sent but not acknowledged yet; skip capturing beyond that
const MAX_SIDE = 1280; // the server stores frames at most this large anyway
const MAX_STREAMED_POINTS = 30000; // points added between two rebuilds; the next rebuild resets them
const DEBUG = new URLSearchParams(window.location.search).has("debug"); // ?debug=1: a line of numbers over the camera

// Phases:
//   "idle"       → explanation and a start button
//   "starting"   → camera permission, creating the scan, connecting
//   "scanning"   → frames stream to the live service, feedback comes back
//   "finishing"  → waiting for the server's last analysis
//   "processing" → full reconstruction on the API (we poll its status)
//   "done"       → ok, incomplete or failed (see `scan`)
//   "error"      → something broke; `error` says what
// Part of the New scan page (pages/Scan.jsx), which tells it `onBusy`: called with true while a
// scan is under way, so the page hides its switch; and `support`, what it found out about the
// camera (utils/device.js cameraAvailability), to say before the start why it may not work.
export default function LiveScan({ onBusy, support = null } = {}) {
  const t = useT();
  const [phase, setPhase] = useState("idle");
  const [error, setError] = useState(null);
  const [scanId, setScanId] = useState(null);
  const [aspect, setAspect] = useState(16 / 9);
  const [accepted, setAccepted] = useState(0);
  const [latency, setLatency] = useState(null);
  const [rejection, setRejection] = useState(null);
  const [progress, setProgress] = useState(null);
  const [structure, setStructure] = useState(null); // rough model, replaced on every rebuild
  const [overlay, setOverlay] = useState(null); // { pose, points, trail } for that model, per placed frame
  const [scan, setScan] = useState(null); // GET /api/scans/{id} after finishing
  const [kept, keep, clearKept] = useAutoSave(); // its entry in My scans, from the moment the server created it

  const videoRef = useRef(null);
  const streamRef = useRef(null);
  const sessionRef = useRef(null);
  const captureTimer = useRef(null);
  const inFlight = useRef(0);
  const motion = useRef(null); // the phone's sensors (motion.js)
  const gate = useRef(null); // which frames to send (frameGate.js)
  const capturedAt = useRef(new Map()); // frame name → when it was taken, for the gyroscope overlay
  const [localHint, setLocalHint] = useState(null); // what the phone itself says now
  const [localCoverage, setLocalCoverage] = useState(() => Array(SECTORS).fill(false)); // from the compass of kept frames
  const [flash, setFlash] = useState(0); // bumps on every kept frame
  const canvas = useRef(null);
  const scanIdRef = useRef(null); // the session callbacks need the id before the state update lands
  // The button pressed (Start, Finish, Try again) is gone after each phase: the keyboard focus goes
  // to what took its place (Finish while scanning, else the panel below).
  const panel = useRef(null);
  const finishButton = useRef(null);
  const overlayView = useRef(null); // the full-screen camera view
  const [webgl] = useState(hasWebGL); // without it the scan still works, only without its 3D points

  function stopCapture() {
    clearInterval(captureTimer.current);
    captureTimer.current = null;
  }

  function stopCamera() {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }

  function fail(problem) {
    stopCapture();
    stopCamera();
    sessionRef.current?.close();
    sessionRef.current = null;
    const err = cameraError(problem); // a refused or missing camera in words
    setError({ message: err.message ?? String(err), hint: err.hint, lang: err.lang });
    setPhase("error");
  }

  const busy = ["starting", "scanning", "finishing", "processing"].includes(phase);
  useEffect(() => {
    onBusy?.(busy);
  }, [busy, onBusy]);
  useEffect(() => () => onBusy?.(false), [onBusy]);

  // Everything is torn down when the user leaves the page.
  useEffect(() => {
    motion.current = createMotion();
    return () => {
      motion.current.stop();
      stopCapture();
      stopCamera();
      sessionRef.current?.close();
    };
  }, []);

  // Every CHECK_INTERVAL_MS: the gate looks at the camera image and the sensors, says what to
  // do, and decides whether this frame is worth sending. Only kept frames go to the server.
  function checkFrame() {
    const session = sessionRef.current;
    const video = videoRef.current;
    if (!session?.isOpen() || !video?.videoWidth) return;
    const now = Date.now();
    const { keep, hint } = gate.current.check(video, motion.current, now, inFlight.current < MAX_IN_FLIGHT);
    setLocalHint((old) => (old?.code === hint?.code ? old : hint));
    if (!keep) return;

    const scale = Math.min(1, MAX_SIDE / Math.max(video.videoWidth, video.videoHeight));
    canvas.current ??= document.createElement("canvas");
    canvas.current.width = Math.round(video.videoWidth * scale);
    canvas.current.height = Math.round(video.videoHeight * scale);
    canvas.current.getContext("2d").drawImage(video, 0, 0, canvas.current.width, canvas.current.height);

    const { heading, tilt } = motion.current;
    if (heading != null) {
      const sector = Math.floor(((heading % 360) + 360) % 360 / (360 / SECTORS));
      setLocalCoverage((old) => (old[sector] ? old : old.map((v, i) => v || i === sector)));
    }
    setFlash((n) => n + 1); // the flash: ScanHud.jsx

    inFlight.current += 1;
    canvas.current.toBlob(
      (jpeg) => {
        if (!jpeg) {
          inFlight.current -= 1;
          return;
        }
        session.sendFrame(jpeg, { heading, tilt, captured_at: now }).then((taken) => {
          if (!taken) inFlight.current = Math.max(0, inFlight.current - 1); // rate-limited: no answer will come for it
        });
      },
      "image/jpeg",
      0.85
    );
  }

  function handleMessage(message) {
    switch (message.type) {
      case "ready":
        setAccepted(message.frames);
        setPhase("scanning");
        inFlight.current = 0;
        gate.current = createFrameGate();
        captureTimer.current = setInterval(checkFrame, CHECK_INTERVAL_MS);
        break;
      case "frame":
        inFlight.current = Math.max(0, inFlight.current - 1);
        if (message.captured_at) setLatency(Date.now() - message.captured_at);
        if (message.accepted) {
          touchScan(scanIdRef.current); // My scans lists it "In progress" while frames come in
          if (message.name && message.captured_at) capturedAt.current.set(message.name, message.captured_at);
          setAccepted((n) => n + 1);
          setRejection(null);
        } else {
          setRejection(message.error);
          if (message.error?.code === "scan_full") stopCapture();
        }
        break;
      case "progress":
        setProgress(message);
        break;
      case "structure":
        // A rebuild has its own coordinate frame: start over from its cameras and latest view.
        setStructure(message);
        setOverlay({ version: message.version, pose: message.latest, points: [], trail: message.cameras });
        break;
      case "pose":
        // Where the newest frame was taken, plus the points triangulated since: the overlay follows
        // the camera and grows between rebuilds.
        setOverlay((old) =>
          old && old.version === message.version
            ? {
                ...old,
                pose: message.pose,
                points: old.points.length < MAX_STREAMED_POINTS ? old.points.concat(message.points) : old.points,
                trail: old.trail.concat([cameraCentre(message.pose)]),
              }
            : old
        );
        break;
      case "finished":
        sessionRef.current?.close();
        sessionRef.current = null;
        stopCamera();
        startProcessing();
        break;
      case "error":
        fail(message.error);
        break;
    }
  }

  async function startProcessing() {
    setPhase("processing");
    try {
      const scan = await processScan(scanIdRef.current);
      setScan(scan); // in My scans since it was created; the result panel renames it
    } catch (err) {
      fail(err);
    }
  }

  async function start(existingId = null) {
    prepareNotifications(); // ask now (during the click), so we may ping the user when it is done
    setPhase("starting");
    setError(null);
    setRejection(null);
    setScan(null);
    setProgress(null); // a new session starts its own rough model: nothing from the last one applies
    setStructure(null);
    setOverlay(null);
    setLatency(null);
    setLocalHint(null);
    setLocalCoverage(Array(SECTORS).fill(false));
    capturedAt.current = new Map();
    if (!existingId) clearKept();
    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw Object.assign(new Error(translate("recording.live.noCamera")), {
          hint: translate("recording.live.noCameraHint"),
        });
      }
      await requestOrientationPermission(); // iOS asks here; it must happen during the tap
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
      streamRef.current = stream;
      const video = videoRef.current;
      video.srcObject = stream;
      await video.play();
      setAspect(video.videoWidth / video.videoHeight || 16 / 9);

      let id = existingId;
      if (!id) {
        const created = await createScan();
        id = created.id;
        keep(created, LIVE_ENTRY); // in My scans at once: a page closed mid-scan still leaves it listed
      }
      scanIdRef.current = id;
      setScanId(id);
      sessionRef.current = openLiveSession(id, {
        onMessage: handleMessage,
        onClose: (event) => {
          if (sessionRef.current) fail(new Error(translate("recording.live.connectionClosed", { code: event.code })));
        },
      });
    } catch (err) {
      fail(err);
    }
  }

  function finish() {
    stopCapture();
    setPhase("finishing");
    sessionRef.current?.finish();
  }

  // After finishing: poll the scan until reconstruction is done.
  usePollScan(scanId, phase === "processing", {
    onScan: setScan,
    onFinished: (latest) => {
      setPhase("done");
      notifyScanDone({ ok: latest.status !== "failed" });
    },
    onError: fail,
  });

  // /scan?mode=live&scan=<id> opens the result of an existing scan (to look at it again, or share the link).
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("scan");
    if (!id) return;
    scanIdRef.current = id;
    setScanId(id);
    getScan(id)
      .then((s) => {
        setScan(s); // listed if this browser made it; else the result panel offers to add it
        setPhase(s.status === "processing" ? "processing" : "done");
      })
      .catch(fail);
  }, []);

  const live = phase === "starting" || phase === "scanning"; // the full-screen camera view
  useKeepFocus(phase === "scanning" ? finishButton : panel, phase);
  useInertOutside(overlayView, live); // the page under the camera view is out of reach, also for a screen reader
  // One instruction at a time: a rejected frame, then what the phone sees right now (instant),
  // then the server's hints (slower). No "turn right/left" guidance or edge arrow in Live (turned
  // off on purpose): the ring on the map shows which directions are still missing.
  const coverage = localCoverage.map((v, i) => v || Boolean(progress?.coverage?.[i]));
  const hint = rejection
    ? { code: rejection.code, message: `${rejection.message} ${rejection.hint}`, level: "warn", lang: SERVER_LANGUAGE }
    : (localHint ?? serverHint(progress?.hints?.[0]));
  const following = Boolean(motion.current?.supported);
  const shownHint = useSteadyHint(phase === "scanning" ? hint : null);
  const overlayAge = overlay?.pose ? accepted - (frameIndex(overlay.pose.name) + 1) : null;
  const mapPoints = useMemo(() => (structure ? structure.points.concat(overlay?.points ?? []) : []), [structure, overlay?.points]);
  const filmed = coverage.filter(Boolean).length;
  const complete = Boolean(progress?.complete);
  // The instruction slot: the hint, else the server's verdict, as the AR scan's last hint.
  const shownOrDone = shownHint ?? (complete ? { code: "complete", message: t("recording.hint.complete"), level: "ok" } : null);

  return (
    <div className="live">
      {scanId && (
        // The full id is in the link: long-press to copy it, or open it later to see the result.
        <a className="muted live-scan-id" href={`/scan?mode=live&scan=${scanId}`} title={scanId}>
          {t("recording.scanLink", { id: scanId.slice(0, 8) })}
        </a>
      )}

      {phase === "idle" && (
        <div className="live-intro">
          {/* The rest (the points, the map, the instructions) is behind the "?". */}
          <div className="help-row">
            <p className="muted">{t("recording.live.intro")}</p>
            <LiveHelp />
          </div>
          {support?.ok === false && <p className="error">{support.why}</p>}
          <button className="button scan-start" onClick={() => start()}>
            {t("recording.live.start")}
          </button>
        </div>
      )}
      {phase === "starting" && (
        <p className="muted" role="status">
          {t("recording.live.startingCamera")}
        </p>
      )}
      <SavedStatus kept={kept} />
      {phase === "error" && kept && !kept.stored && <SavedLine kept={kept} />}

      {/* Full screen while scanning, laid out as the AR mode (ScanHud.jsx). The video stays
          mounted. Laid over the page, so Tab stays inside it, and the page under it is inert. */}
      <div ref={overlayView} className={`scan-overlay live-view ${live ? "active" : ""}`} onKeyDown={(event) => live && trapTab(event, event.currentTarget)}>
        {/* the page's own heading is out of reach under it (inert): the view's, for a screen reader */}
        {live && <h1 className="sr-only">{t("recording.live.heading")}</h1>}
        <div className="live-stage" style={{ aspectRatio: aspect, "--aspect": aspect }}>
          <video ref={videoRef} className="live-video" muted playsInline aria-label={t("recording.camera")} />
          {webgl && structure && overlay?.pose && (
            <ErrorBoundary fallback={null}>
            <Suspense fallback={null}>
              <StructureOverlay
                points={structure.points}
                newPoints={overlay.points}
                pose={overlay.pose}
                // fix 1: turn the server's last camera by how far the phone turned since that frame
                predict={following ? (name) => motion.current.cameraDelta(capturedAt.current.get(name), Date.now()) : null}
              />
            </Suspense>
            </ErrorBoundary>
          )}
        </div>

        {phase === "starting" && <HintPill className="scan-starting">{t("recording.starting")}</HintPill>}
        {phase === "scanning" && (
          <ScanHud
            stats={[
              { key: "frames", text: t(accepted === 1 ? "recording.live.frames.one" : "recording.live.frames.other", { count: accepted }) },
              { key: "coverage", text: t("recording.hud.sides", { filmed, total: coverage.length }), tone: filmed === coverage.length ? "ok" : undefined },
              ...(progress?.registered != null ? [{ key: "placed", text: t("recording.live.placed", { count: progress.registered }) }] : []),
            ]}
            recording={rejection?.code !== "scan_full"}
            help={<LiveHelp tone="dark" className="scan-help" />}
            hint={shownOrDone}
            flash={flash}
            map={<LiveMinimap points={mapPoints} path={overlay?.trail ?? []} pose={overlay?.pose ?? null} coverage={coverage} heading={motion.current?.heading ?? null} />}
            finish={{ label: complete ? t("recording.finish") : t("recording.finishAnyway"), onClick: finish, ref: finishButton, ready: complete }}
            debug={
              DEBUG && (
                <>
                  {latency ?? "-"} ms · structure {overlayAge == null ? "-" : overlayAge <= 1 ? "now" : `${overlayAge} frames ago`} · {mapPoints.length} points ·{" "}
                  {following ? "gyro" : "no gyro"} · coverage: {localCoverage.some(Boolean) ? "compass" : (progress?.coverage_source ?? "-")} · hint: {shownHint?.code ?? "-"}
                </>
              )
            }
          />
        )}
      </div>

      {phase === "finishing" && (
        <div className="live-panel" ref={panel} tabIndex={-1}>
          <div className="live-status" role="status">
            <span className="spinner" aria-hidden="true" />
            <span>{t("recording.live.finishing")}</span>
          </div>
        </div>
      )}

      {(phase === "processing" || phase === "done") && <ResultPanel ref={panel} phase={phase} scan={scan} entry={LIVE_ENTRY} onScanMore={() => start(scanIdRef.current)} onRestart={() => start()} />}

      {phase === "error" && (
        <div className="live-panel" ref={panel} tabIndex={-1}>
          <p className="error" role="alert" lang={error?.lang}>{error?.message}</p>
          {error?.hint && <p className="muted" lang={error.lang}>{error.hint}</p>}
          <button className="button" onClick={() => start()}>
            {t("common.retry")}
          </button>
        </div>
      )}
    </div>
  );
}

// Camera centre in the model, from a COLMAP cam_from_world [R | t]: -Rᵀ t.
function cameraCentre({ cam_from_world: m }) {
  return [0, 1, 2].map((i) => -(m[0][i] * m[0][3] + m[1][i] * m[1][3] + m[2][i] * m[2][3]));
}

// "frame_00041.jpg" → 41
function frameIndex(name) {
  return Number.parseInt(name.replace(/\D/g, ""), 10);
}

// Compass heading and tilt for the frame headers, when the phone has them. Desktop browsers do
// not: the live service then judges coverage from its 3D model instead.
// heading: degrees clockwise from north. tilt: DeviceOrientationEvent.beta (front-back, degrees).
async function requestOrientationPermission() {
  // iOS 13+ only; elsewhere the events just arrive (or never do, on desktop).
  if (typeof DeviceOrientationEvent?.requestPermission === "function") {
    await DeviceOrientationEvent.requestPermission().catch(() => "denied");
  }
}

// The server's hints carry no level: the ones that say something went wrong are drawn red, as the
// AR scan's "Tracking lost" and "Blurry" (the same codes, the same look).
const SERVER_WARNINGS = new Set(["tracking_lost", "blurry"]);

// The same hints in this page's words (and language), by code; an unknown code keeps the server's text.
const SERVER_HINTS = {
  tracking_lost: "recording.server.trackingLost",
  blurry: "recording.server.blurry",
  partial_coverage: "recording.server.partialCoverage",
  uncovered_directions: "recording.server.uncoveredDirections",
  keep_going: "recording.server.keepGoing",
};

function serverHint(hint) {
  if (!hint) return null;
  const key = SERVER_HINTS[hint.code];
  return { ...hint, message: key ? translate(key) : hint.message, lang: key ? undefined : SERVER_LANGUAGE, level: SERVER_WARNINGS.has(hint.code) ? "warn" : "info" };
}

// The phone judges 8 frames a second, so a hint can flicker on and off. Show one only after it
// lasted HINT_APPEAR_MS, keep it at least HINT_MIN_MS, and let it go only after it was gone as long.
const HINT_APPEAR_MS = 300;
const HINT_MIN_MS = 1500;

function useSteadyHint(hint) {
  const [shown, setShown] = useState(null);
  const shownAt = useRef(0);
  const code = hint?.code ?? null;
  const latest = useRef(hint);
  latest.current = hint;
  useEffect(() => {
    if ((shown?.code ?? null) === code) return;
    const wait = Math.max(HINT_APPEAR_MS, shownAt.current + HINT_MIN_MS - Date.now());
    const timer = setTimeout(() => {
      setShown(latest.current);
      shownAt.current = Date.now();
    }, wait);
    return () => clearTimeout(timer);
  }, [code, shown]);
  return shown;
}
