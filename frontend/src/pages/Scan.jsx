import { Component, lazy, startTransition, Suspense, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import ModeScale from "../components/newscan/ModeScale";
import { useHeavyRoom, usePausedRoom } from "../components/newscan/roomMotion";
import { getVideoRules } from "../api/videoRules";
import { useT } from "../i18n";
import { arSupport, cameraAvailability, isHandheld } from "../utils/device";
import { liteMode } from "../utils/motion";
import { usePageTitle } from "../utils/page";
import LiveScan from "./LiveScan";
import Upload from "./Upload";
import "./ScanPhone.css";

// The XR page has its own chunk (components/xr/), only loaded when it is chosen.
const XrScan = lazy(() => import("./XrScan"));

// The poster's parts (ScanPoster.jsx): their own chunk, loaded only where the poster is drawn. If
// it cannot be downloaded (the connection dropped, a new version went out), the page falls back to
// the phone's layout, which needs none of it (PosterFallback, below).
const poster = () =>
  import("./ScanPoster").catch((err) => {
    throw Object.assign(err, { posterChunk: true });
  });
const ScanRoom = lazy(() => poster().then((m) => ({ default: m.ScanRoom })));
const RoomPause = lazy(() => poster().then((m) => ({ default: m.RoomPause })));
const TagHead = lazy(() => poster().then((m) => ({ default: m.TagHead })));
const Recommendation = lazy(() => poster().then((m) => ({ default: m.Recommendation })));

// One page for every way to scan (progressive enhancement): videos are uploaded (Upload, also for
// testing), or the camera streams to the live service (Live), or the phone tracks itself with
// WebXR (AR). It starts on the best one this device supports, and says why. The ways are the
// same block of type (ModeScale.jsx) in two layouts:
//   - a computer or tablet (720px and up): a poster (design decision 30, ScanPoster.jsx and
//     Scan.css): the room of points behind the whole page, the block of words, the chosen way's
//     spec sheet ("the tag") with its own page in it;
//   - a phone, and lite mode anywhere (ScanPhone.css): no room; the headline, then the ways as
//     rows as wide as the screen, the chosen one opening under its row into its sheet: its line,
//     its "?", a warning if this device cannot, and Start. The poster's code is not loaded.
// The layout follows the screen (rotating a tablet, resizing a window), but never during a scan:
// the way's own page stays the same element across both layouts, so its state (a chosen video)
// is kept, and a scan under way is never torn down.
// /scan?mode=xr|live|upload picks one directly (and /xr, /live, /upload lead here).
const MODES = [
  // Each way's own page explains it (and says what it needs if this device cannot). tag, title,
  // heading and summary are keys of i18n/areas/newscan.js.
  {
    key: "upload",
    label: "Upload",
    tag: "newscan.tag.available",
    title: "newscan.upload.title",
    heading: "newscan.upload.heading",
    summary: "newscan.upload.summary",
    adds: ["newscan.gain.model"],
    gives: "newscan.givesText.upload",
  },
  {
    key: "live",
    label: "Live",
    tag: "newscan.tag.available",
    title: "newscan.live.title",
    heading: "newscan.live.heading",
    summary: "newscan.live.summary",
    adds: ["newscan.gain.points", "newscan.gain.map"],
    gives: "newscan.givesText.live",
  },
  {
    key: "xr",
    label: "AR",
    tag: "newscan.tag.best",
    title: "newscan.xr.title",
    heading: "newscan.xr.heading",
    summary: "newscan.xr.summary",
    adds: ["newscan.gain.metres"],
    gives: "newscan.givesText.xr",
  },
];

// The way to recommend, and why: the best one this device can do. On a computer (no touch screen
// as the main pointer) Upload, even with a webcam: scanning means walking through the room, and
// carrying a laptop around it is no way to film; Live stays available there.
function recommend(support, handheld, t) {
  const can = (key) => support[key]?.ok;
  if (can("xr")) {
    return { key: "xr", why: [t("newscan.why.ar")] };
  }
  const notAr = [support.xr?.why];
  if (can("live") && handheld) return { key: "live", why: [t("newscan.why.live"), ...notAr] };
  if (!handheld) {
    return {
      key: "upload",
      why: [
        t("newscan.why.computer"),
        can("live") && t("newscan.why.computerLive"),
      ],
    };
  }
  return { key: "upload", why: [...notAr, support.live?.why] };
}

// A way this device cannot do, in a few words: over its word and as its status on the tag (its page
// says the whole reason).
function shortWhy(key, answer, t) {
  if (answer?.reason === "https") return t("newscan.short.https");
  if (key === "xr") return t("newscan.short.arPhone");
  if (answer?.blocked) return t("newscan.short.blocked");
  if (answer?.reason === "noCamera") return t("newscan.short.noCamera");
  return t("newscan.short.unavailable");
}

// A phone (as in Scan.css): the phone layout. Followed live; the change is a transition, so the
// page keeps showing the old layout until the new one's code is loaded.
const PHONE = "(max-width: 719px)";
function usePhone() {
  const [phone, setPhone] = useState(() => window.matchMedia?.(PHONE).matches ?? false);
  useEffect(() => {
    const list = window.matchMedia?.(PHONE);
    if (!list) return;
    const update = () => startTransition(() => setPhone(list.matches));
    update();
    list.addEventListener?.("change", update);
    return () => list.removeEventListener?.("change", update);
  }, []);
  return phone;
}

export default function Scan() {
  const t = useT();
  const [params, setParams] = useSearchParams();
  // What this device can do (utils/device.js): { ok, why } for each way. xr null: still checking.
  // live null: still checking too (the camera's permission and whether there is one).
  const [support, setSupport] = useState(() => ({ xr: null, live: null, upload: { ok: true } }));
  const [busy, setBusy] = useState(false); // a scan is under way: no switching
  const turning = useHeavyRoom(); // the room turns (a computer, full motion): it can be paused
  const [paused, setPaused] = usePausedRoom();
  // Said to a screen reader when the way changes, not when the page opens: then the
  // recommendation (a status of its own) is what is heard.
  const [changed, setChanged] = useState(false);
  // Which layout: the phone's on a phone and in lite mode (a weak device: no room, the lightest
  // page), else the poster. Kept as it is while a scan is under way.
  const [lite] = useState(liteMode);
  const phone = usePhone();
  const [posterFailed, setPosterFailed] = useState(false); // its chunk did not download
  const fits = lite || phone || posterFailed ? "phone" : "poster";
  const [layout, setLayout] = useState(fits);
  if (!busy && layout !== fits) setLayout(fits);
  const plain = layout === "phone";

  useEffect(() => {
    let cancelled = false;
    const set = (key) => (answer) => !cancelled && setSupport((s) => ({ ...s, [key]: answer }));
    cameraAvailability().then(set("live"), () => set("live")({ ok: true }));
    arSupport().then(set("xr"));
    return () => {
      cancelled = true;
    };
  }, []);

  const asked = params.get("mode");
  const checking = support.xr === null || support.live === null;
  const recommendation = checking ? null : recommend(support, isHandheld(), t);
  const best = recommendation?.key;
  // Until the checks answer, wait instead of flashing the fallback.
  const mode = MODES.some((m) => m.key === asked) ? asked : checking ? null : best;
  const chosen = MODES.find((m) => m.key === mode) ?? null;
  // Where the choice came from, for the poster's change of way (Scan.css): "up" to a more capable
  // way, "down" to a less capable one; none when the page opens. Set while rendering, so the new
  // way is drawn moving the right way from its first frame.
  const [moved, setMoved] = useState({ mode, from: -1, direction: undefined });
  if (moved.mode !== mode) {
    const from = MODES.findIndex((m) => m.key === moved.mode);
    const to = MODES.findIndex((m) => m.key === mode);
    setMoved({ mode, from, direction: from >= 0 && to >= 0 ? (to > from ? "up" : "down") : undefined });
  }
  // The tab says which way is open: "AR scan · RoomReset". A page that only works (camera, upload)
  // is of no use in search results.
  usePageTitle(chosen ? t(chosen.title) : t("nav.newScan"), { noindex: true });

  // What a video needs (api/videoRules.js), asked as the page opens, whichever way is chosen:
  // Upload then opens with it, its form at its own height from the first frame (not a line of
  // "loading" that pushed the page past the screen). Upload asks again if this failed.
  useEffect(() => {
    getVideoRules().catch(() => {});
  }, []);

  function choose(key) {
    const next = new URLSearchParams(params);
    next.set("mode", key);
    next.delete("scan"); // an opened result belongs to the mode it was made with
    setParams(next, { replace: true });
    setChanged(true);
  }

  const tagOf = (m) =>
    support[m.key] === null ? t("newscan.tag.checking") : m.key === best ? t("newscan.tag.recommended") : support[m.key].ok ? t(m.tag) : shortWhy(m.key, support[m.key], t);
  const options = MODES.map((m, i) => ({
    key: m.key,
    label: m.label,
    tag: tagOf(m),
    // what the way adds to the one before it (the first: what it gives), and the whole of it
    adds: m.adds.map((a) => (i > 0 ? `+ ${t(a)}` : t(a))),
    gives: t(m.gives),
    unavailable: support[m.key]?.ok === false,
    recommended: m.key === best,
  }));
  const position = chosen ? MODES.indexOf(chosen) : -1;

  // While a scan is under way (or its result is open) only the title and the scan are shown. Both
  // layouts are one tree: each part in the same place in it, so the way's own page (the section's
  // last child) is the same element in both.
  return (
    <PosterFallback key={posterFailed ? "plain" : "poster"} onFail={() => setPosterFailed(true)}>
      <Suspense fallback={null}>
        <div className={plain ? "scan-phone" : "scan-page"} data-busy={busy || undefined} data-direction={moved.direction}>
          {!plain && !busy && <ScanRoom mode={mode} paused={paused} />}
          <div className={plain ? "scan-phone-head" : "scan-head"}>
            <h1 className={plain ? "scan-phone-title" : "scan-title"}>{t("nav.newScan")}</h1>
            {/* keyed: a changed recommendation comes in anew (motion.css) */}
            {!busy &&
              recommendation &&
              (plain ? (
                <PhoneLede key={recommendation.key} modes={MODES} recommendation={recommendation} warnings={[support.xr?.why, support.live?.why]} />
              ) : (
                <Recommendation key={recommendation.key} modes={MODES} recommendation={recommendation} />
              ))}
            {!plain && !busy && turning && <RoomPause paused={paused} onChange={setPaused} />}
          </div>

          <div className={plain ? "scan-phone-ways" : "scan-side"}>
            {!busy && <ModeScale options={options} value={mode} onChange={choose} label={t("newscan.wayToScan")} layout={plain ? "rows" : "column"} />}
            {/* the tag; on a phone the sheet under the chosen row; while a scan is under way, a plain
                panel */}
            <section
              className={busy ? "scan-busy-panel" : plain ? "scan-sheet" : "scan-tag"}
              aria-label={chosen ? t(chosen.heading) : t("nav.newScan")}
              data-at={position}
            >
              {!plain && chosen && !busy && <TagHead modes={MODES} mode={chosen} position={position} />}
              <div className="scan-mode-page">
                {mode === null && <p className="muted" role="status">{t("newscan.checking")}</p>}
                {mode === "xr" && (
                  <Suspense fallback={<p className="muted" role="status">{t("common.loading")}</p>}>
                    <XrScan key="xr" onBusy={setBusy} support={support.xr} />
                  </Suspense>
                )}
                {mode === "live" && <LiveScan key="live" onBusy={setBusy} support={support.live} />}
                {mode === "upload" && <Upload key="upload" onBusy={setBusy} />}
              </div>
            </section>
          </div>

          {/* What a screen reader hears when the way changes (the radio itself says its name). */}
          <p className="sr-only" role="status" aria-live="polite">
            {changed && chosen && !busy ? `${t(chosen.heading)}. ${t(chosen.summary)}` : ""}
          </p>
        </div>
      </Suspense>
    </PosterFallback>
  );
}

// Catches the poster's chunk failing to download and says so (onFail), so the page is drawn in
// the phone's layout instead of the app's "This page could not be loaded" (components/
// ErrorBoundary.jsx). Keyed by the page on that, so it starts afresh. Any other error is the app's
// error boundary's, as ever.
class PosterFallback extends Component {
  state = { error: null };

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error) {
    if (error?.posterChunk) this.props.onFail();
  }

  render() {
    if (this.state.error && !this.state.error.posterChunk) throw this.state.error;
    return this.state.error ? null : this.props.children;
  }
}

// ---------- the phone layout ----------

// The headline's second line: which way suits this device, in grey under "New scan"; then the
// first reason, small, unless it is a device's warning (`warnings`): the open way's sheet says
// that where it matters, and it would show twice (on a short phone no reason at all:
// ScanPhone.css).
function PhoneLede({ modes, recommendation, warnings = [] }) {
  const t = useT();
  const label = modes.find((m) => m.key === recommendation.key).label;
  const [first] = recommendation.why.filter((why) => why && !warnings.includes(why));
  return (
    <p className="scan-phone-lede" role="status">
      <span className="scan-phone-say">
        {t("newscan.useBefore")} <strong>{label}</strong> {t("newscan.useAfter")}
      </span>
      {first && <span className="scan-phone-why"> {first}</span>}
    </p>
  );
}
