import { Link } from "react-router";
import { findPair, findScan, scanName } from "../../api/library";
import { SERVER_LANGUAGE, locale, useT } from "../../i18n";
import ProgressBar from "../ProgressBar";
import StateRoom from "../room/StateRoom";
import PointSnapshot from "./PointSnapshot";
import ProgressivePreview from "./ProgressivePreview";
import "./ScanState.css";

// What the viewer (pages/ScanViewer.jsx) shows instead of the 3D view while a scan or a
// comparison is not ready: still being built, failed, or in need of more footage; and, as
// ScanUnavailable, when it cannot be loaded at all. Whatever is known is shown (the step and how
// far it is, the frames, the model so far, the reason and what to do), next to a small drawing
// of the situation (components/room/StateRoom.jsx) where there is no model to show.
//
// `scan` is what api/viewer.js getScan gives: a single scan (kind "single", with model, preview,
// mode, createdAt) or a comparison (before and after ids, recordings), or a built-in example.

const MODES = { AR: "viewer.state.mode.AR", Live: "viewer.state.mode.Live", Upload: "viewer.state.mode.Upload" }; // i18n keys
const MODE_KEYS = { AR: "xr", Live: "live", Upload: "upload" }; // /scan?mode=…
// In the chosen language (the components below re-render when it changes: useT).
const number = (n) => Number(n).toLocaleString(locale());
const date = (iso) => new Date(iso).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" });

export default function ScanState({ scan }) {
  return scan.kind === "single" ? <SingleState scan={scan} /> : <PairState scan={scan} />;
}

// ---------- one scan ----------

function SingleState({ scan }) {
  const { status, model = {}, preview, progress, error, mode, createdAt } = scan;
  const processing = status === "processing";
  const incomplete = status === "incomplete";
  const percent = progress?.percent ?? 0;
  const t = useT();
  const title = t(processing ? "viewer.state.building" : incomplete ? "viewer.state.needsMore" : "viewer.state.notBuilt");

  const facts = [
    createdAt && [t("viewer.state.recorded"), <time dateTime={createdAt}>{date(createdAt)}</time>],
    MODES[mode] && [t("viewer.state.madeWith"), t(MODES[mode])],
    model.frames > 0 && [t("viewer.state.framesReceived"), number(model.frames)],
    processing && preview?.num_frames > 0 && [t("viewer.state.placedSoFar"), t("viewer.state.placedSoFarValue", { frames: number(preview.num_frames), points: number(preview.num_points) })],
    !processing && model.frames > 0 && [t("viewer.state.placed"), t("viewer.state.placedValue", { registered: number(model.registered ?? 0), frames: number(model.frames) })],
    !processing && model.points > 0 && [t("viewer.state.points"), number(model.points)],
  ];

  // The model so far: while processing, and what was built before a scan stopped (the newest
  // preview is kept). Without one, the drawing.
  const art = preview?.version ? (
    <figure className="state-model">
      <div className="viewer-canvas viewer-preview state-model-view">
        <ProgressivePreview scanId={scan.id} version={preview.version} />
      </div>
      <figcaption className="muted">
        {t(processing ? "viewer.state.soFar" : "viewer.state.beforeStop")}
      </figcaption>
    </figure>
  ) : (
    <div className="state-art">
      <StateRoom kind={processing ? "processing" : incomplete ? "incomplete" : "failed"} progress={percent / 100} />
      {processing && <p className="muted state-caption">{t("viewer.state.appearsSoon")}</p>}
    </div>
  );

  return (
    <section className={`scan-state${preview?.version ? " has-model" : ""}`} aria-labelledby="scan-state-title">
      <div className="state-text">
        <h2 id="scan-state-title">{title}</h2>
        {processing ? (
          <Progress progress={progress} percent={percent} polls />
        ) : (
          <Reason error={error} fallback={t("viewer.state.stopped")} />
        )}
        <Facts facts={facts} />
        {!processing && (
          <div className="state-actions">
            {incomplete && mode === "Live" && (
              <Link to={`/scan?mode=live&scan=${scan.id}`} className="button">
                {t("viewer.state.scanMore")}
              </Link>
            )}
            <Link to={MODE_KEYS[mode] ? `/scan?mode=${MODE_KEYS[mode]}` : "/scan"} className={`button${incomplete && mode === "Live" ? " secondary" : ""}`}>
              {t("viewer.state.recordAgain")}
            </Link>
            {mode !== "Upload" && (
              <Link to="/scan?mode=upload" className="button secondary">
                {t("viewer.state.uploadInstead")}
              </Link>
            )}
          </div>
        )}
      </div>
      {art}
    </section>
  );
}

// ---------- a comparison ----------

function PairState({ scan }) {
  const { status, progress, error, recordings = {} } = scan;
  const processing = status === "processing";
  const which = error?.recording; // the recording that failed, or null: the comparison itself
  const percent = progress?.percent ?? 0;
  const misaligned = !processing && !which && (error?.code === "alignment_failed" || /align/i.test(error?.message ?? ""));
  const weak = misaligned ? weaker(recordings) : null;
  const t = useT();

  let title = t("viewer.state.pairFailed");
  if (processing) title = t(progress?.step?.startsWith("Comparing") ? "viewer.state.comparing" : "viewer.state.buildingTwo");
  else if (which) title = t(status === "incomplete" ? "viewer.state.sideNeedsMore" : "viewer.state.sideNotBuilt", { side: t(`viewer.side.${which}`) });
  else if (misaligned) title = t("viewer.state.misaligned");

  const kind = processing ? "processing" : misaligned ? "misaligned" : status === "incomplete" ? "incomplete" : "failed";
  const real = Boolean(scan.before && scan.after); // a built-in example has no scans of its own

  return (
    <>
      <section className="scan-state" aria-labelledby="scan-state-title">
        <div className="state-text">
          <h2 id="scan-state-title">{title}</h2>
          {processing ? (
            <Progress progress={progress} percent={percent} polls={!scan.example} />
          ) : (
            <Reason error={error} fallback={t("viewer.state.pairStopped")} />
          )}
          {weak && (
            <p className="state-weak">
              {t("viewer.state.weak", {
                side: t(`viewer.side.${weak.which}`),
                points: number(weak.mine.points),
                registered: number(weak.mine.registered),
                frames: number(weak.mine.frames),
                otherPoints: number(weak.other.points),
                otherRegistered: number(weak.other.registered),
                otherFrames: number(weak.other.frames),
              })}
            </p>
          )}
          {!processing && (
            <div className="state-actions">
              <Link to="/scan" className="button">
                {t("viewer.state.recordRoomAgain")}
              </Link>
            </div>
          )}
        </div>
        <div className="state-art">
          <StateRoom kind={kind} progress={percent / 100} />
        </div>
      </section>

      <section className="state-pair" aria-labelledby="state-pair-title">
        <h2 id="state-pair-title">{t("viewer.state.twoScans")}</h2>
        <ul className="state-pair-list">
          {["before", "after"].map((side) => (
            <Recording key={side} side={side} id={scan[side]} recording={recordings[side]} real={real}
              trouble={which === side ? status : null} weak={weak?.which === side} />
          ))}
        </ul>
      </section>
    </>
  );
}

// One of the two scans of a comparison: its picture, name (a link to it, where this browser has
// it on its own), how it went and its numbers.
function Recording({ side, id, recording, real, trouble, weak }) {
  const entry = id && findScan(id);
  // A link only to a scan that opens as itself: an older Upload pair is listed under its before
  // scan's id, so that link would open the comparison again.
  const linkable = entry && !findPair(id);
  const t = useT();
  const name = entry ? scanName(entry) : t(`viewer.state.sideScan.${side}`);
  const state = trouble ?? (recording?.status === "ok" ? "ready" : recording?.status);
  const said = ["ready", "processing", "collecting", "failed", "incomplete"].includes(state) ? t(`viewer.state.said.${state}`) : undefined;
  const facts = [
    said && [t("viewer.state.status"), said],
    recording?.frames > 0 && state === "processing" && [t("viewer.state.framesReceived"), number(recording.frames)],
    recording?.frames > 0 && state !== "processing" && [t("viewer.state.placed"), t("viewer.state.placedValue", { registered: number(recording.registered ?? 0), frames: number(recording.frames) })],
    recording?.points > 0 && [t("viewer.state.points"), number(recording.points)],
  ];
  const art = state === "processing" ? "processing" : state === "failed" || state === "collecting" ? "failed" : state === "incomplete" ? "incomplete" : "empty";

  return (
    <li className={`state-recording${weak ? " is-weak" : ""}`}>
      {/* "Before" over its name; a scan without one is just "Before scan" */}
      <h3>
        {entry && <span className="state-side">{t(`viewer.mode.${side}`)}</span>} {linkable ? <Link to={`/scans/${id}`}>{name}</Link> : name}
      </h3>
      {real &&
        (recording?.preview?.version ? (
          <PointSnapshot scanId={id} version={recording.preview.version} label={name} />
        ) : (
          <figure className="snapshot snapshot-missing">
            <StateRoom kind={art} />
            <figcaption className="snapshot-note">{t(state === "processing" ? "viewer.state.previewSoon" : "viewer.state.noPreview")}</figcaption>
          </figure>
        ))}
      {weak && <p className="state-flag">{t("viewer.state.fewer")}</p>}
      <Facts facts={facts} />
    </li>
  );
}

// The scan with clearly less in it, when the comparison could not line the two up: far fewer
// points, or a much smaller share of its frames placed. Null when they are alike.
function weaker(recordings) {
  const { before, after } = recordings;
  if (!(before?.points > 0 && after?.points > 0)) return null;
  const [low, high] = before.points <= after.points ? ["before", "after"] : ["after", "before"];
  const share = (r) => (r.frames ? (r.registered ?? 0) / r.frames : 1);
  const fewer = recordings[low].points / recordings[high].points < 0.6;
  const placed = share(recordings[low]) < 0.75 && share(recordings[high]) - share(recordings[low]) > 0.15;
  return fewer || placed ? { which: low, mine: recordings[low], other: recordings[high] } : null;
}

// ---------- parts ----------

// The step and how far along, as a bar. The step goes in a polite live region (it changes a few
// times per scan); the percentage only in the bar, so a screen reader is not told every 3 seconds.
function Progress({ progress, percent, polls }) {
  const t = useT();
  const step = progress?.step ?? t("viewer.state.waiting");
  return (
    <>
      <ProgressBar label={step} percent={percent} />
      <p className="sr-only" role="status">
        {step}
      </p>
      <p className="muted state-note">
        {t(polls ? "viewer.state.polls" : "viewer.state.example")}
      </p>
    </>
  );
}

// Why it stopped, and what to do about it (a backend ScanError: message and hint, in the server's
// words, so marked as its language: WCAG 3.1.2).
function Reason({ error, fallback }) {
  const t = useT();
  return (
    <div className="state-reason">
      <p className="error" role="alert">
        <span className="sr-only">{t("viewer.state.error")}</span>
        {error?.message ? <span lang={SERVER_LANGUAGE}>{error.message}</span> : fallback}
      </p>
      {error?.hint && (
        <p>
          <strong>{t("viewer.state.whatToTry")}</strong> <span lang={SERVER_LANGUAGE}>{error.hint}</span>
        </p>
      )}
    </div>
  );
}

function Facts({ facts }) {
  const shown = facts.filter(Boolean);
  if (!shown.length) return null;
  return (
    <dl className="state-facts">
      {shown.map(([term, value]) => (
        <div key={term}>
          <dt>{term}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

// ---------- could not be loaded at all ----------

// `error`: { text, status, code, hint } (pages/ScanViewer.jsx). Not found, the server out of
// reach, or anything else; `onRetry` asks again.
export function ScanUnavailable({ error, onRetry }) {
  const missing = error.status === 404 || /not found/i.test(error.text);
  const t = useT();
  const title = t(missing ? "viewer.state.notHere" : "viewer.state.couldNotLoad"); // the alert under it says why
  return (
    <section className="scan-state scan-unavailable" aria-labelledby="scan-state-title">
      <div className="state-text">
        <h1 id="scan-state-title">{title}</h1>
        <p className="error" role="alert">
          <span className="sr-only">{t("viewer.state.error")}</span>
          <span lang={error.lang}>{error.text}</span>
        </p>
        <p>
          {missing
            ? t("viewer.state.missingText")
            : error.hint ? <span lang={error.lang}>{error.hint}</span> : t("viewer.state.retryText")}
        </p>
        <div className="state-actions">
          <Link to="/scans" className="button">
            {t("nav.myScans")}
          </Link>
          {!missing && (
            <button type="button" className="button secondary" onClick={onRetry}>
              {t("common.retry")}
            </button>
          )}
          {missing && (
            <Link to="/scan" className="button secondary">
              {t("nav.newScan")}
            </Link>
          )}
        </div>
      </div>
      <div className="state-art">
        <StateRoom kind="empty" />
      </div>
    </section>
  );
}
