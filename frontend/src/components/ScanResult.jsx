import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { addScan, comparableScans, findScan, isStored, refreshScan, renameScan, saveScan, scanName } from "../api/library";
import { getScan } from "../api/live";
import ComparePicker from "./ComparePicker";
import { DownloadIcon, dayOf } from "./DownloadScan";
import { SERVER_LANGUAGE, translate, useLocale, useT } from "../i18n";
import "../pages/LiveScan.css";

// What every way to scan (Upload, Live, AR) shows once its recording is handed to the server:
// the processing steps, the model growing preview by preview, then the result. The scan is in My
// scans already, since the server created it (useAutoSave below, api/library.js addScan), under a
// default name: here it can be renamed, or compared with an earlier scan. It keeps being built
// in My scans, so the person may leave.

// three.js is big: only load the 3D view once there is a scan to show.
const ProgressivePreview = lazy(() => import("./viewer/ProgressivePreview"));

const POLL_INTERVAL_MS = 2000;

// Steps of backend processing, in order (ProcessingProgress.stage in backend/models.py).
const STEPS = [
  { stage: "features", labelKey: "recording.step.features" },
  { stage: "matching", labelKey: "recording.step.matching" },
  { stage: "mapping", labelKey: "recording.step.mapping" },
  { stage: "finishing", labelKey: "recording.step.finishing" },
];

// While `active`: GET /api/scans/{id} every few seconds. onScan(scan) on every answer,
// onFinished(scan) once when it is no longer processing, onError(err) if a request fails; one the
// server still refused for its rate (429, after http.js waited and tried again) is skipped: the
// next tick asks again. A tick while the last request is still out (waiting to be sent again)
// sends none.
export function usePollScan(scanId, active, { onScan, onFinished, onError }) {
  const handlers = useRef(null);
  handlers.current = { onScan, onFinished, onError }; // the newest ones, without restarting the timer
  useEffect(() => {
    if (!active || !scanId) return;
    let finished = false;
    let asking = false;
    const timer = setInterval(async () => {
      if (asking) return;
      asking = true;
      try {
        const latest = await getScan(scanId);
        if (finished) return;
        handlers.current.onScan(latest);
        if (latest.status !== "processing") {
          finished = true;
          handlers.current.onFinished(latest);
        }
      } catch (err) {
        if (err.status !== 429) handlers.current.onError(err);
      } finally {
        asking = false;
      }
    }, POLL_INTERVAL_MS);
    return () => {
      finished = true;
      clearInterval(timer);
    };
  }, [scanId, active]);
}

// Saving at once, for the pages that record: keep(scan, fields) right after the create call
// answered (library.js addScan: idempotent, so a retry or re-render adds nothing twice). `kept`:
// { entry, stored } of the newest scan kept, for <SavedStatus> and <SavedLine>.
export function useAutoSave() {
  const [kept, setKept] = useState(null);
  const keep = useCallback((scan, fields) => {
    const result = addScan(scan, fields);
    setKept(result);
    return result.entry;
  }, []);
  const clear = useCallback(() => setKept(null), []); // a new scan starts: nothing kept yet
  return [kept, keep, clear];
}

// Says where the scan was saved, to a screen reader, politely and without moving the focus:
// "Saved to My scans as …". Put it on the page once, outside anything that comes and goes: a live
// region is announced when its text changes, not when it appears with it.
export function SavedStatus({ kept }) {
  const t = useT();
  const name = kept && scanName(kept.entry);
  return (
    <p className="sr-only" role="status">
      {!kept ? "" : kept.stored ? t("recording.saved.status", { name }) : t("recording.saved.statusUnstored", { name })}
    </p>
  );
}

// The same for the eyes: a quiet line, or, where this browser keeps no data, a warning with the
// scan's link to bookmark (the scan is not lost: its link opens it on any device).
export function SavedLine({ kept }) {
  const t = useT();
  if (!kept) return null;
  return kept.stored ? <p className="muted saved-note">{t("recording.saved.line", { name: scanName(kept.entry) })}</p> : <UnstoredWarning id={kept.entry.id} />;
}

// Storage blocked or full: the scan is listed only while this page is open.
function UnstoredWarning({ id }) {
  const t = useT();
  const link = `${window.location.origin}/scans/${id}`;
  return (
    <p className="saved-warning">
      {t("recording.saved.unstored")}{" "}
      <a href={link} className="saved-link">
        {link}
      </a>
    </p>
  );
}

// `phase` "processing" or "done"; `onScanMore` (Live only) films more of an incomplete scan.
// `entry` { mode }: how it was made, for adding it to My scans when it is not there (opened by its link).
// `ref`: the panel, focusable by code (pages move the keyboard focus here when it appears).
export function ResultPanel({ phase, scan, entry, onScanMore, onRestart, ref }) {
  const t = useT();
  const locale = useLocale();
  const building = !scan || scan.status === "processing";
  const progress = scan?.progress;
  const current = STEPS.findIndex((s) => s.stage === progress?.stage);
  const usable = scan && (building || scan.status === "ok"); // can still be compared
  // One tree for "building" and "done", with the 3D view always in the same place: React keeps
  // it mounted when processing ends, so the final model replaces the last preview in the view
  // the user turned to, instead of a fresh viewer.
  return (
    <div className={`live-panel building${scan?.status === "ok" ? " has-corner" : ""}`} ref={ref} tabIndex={-1}>
      {scan?.status === "ok" && <DownloadIcon className="panel-corner" files={[downloadFile(scan.id, findScan(scan.id) ?? entry ?? {})]} />}
      {building ? (
        <>
          <ol className="live-steps" aria-label={t("recording.result.steps")}>
            {STEPS.map((s, i) => (
              <li key={s.stage} className={i < current ? "done" : i === current ? "current" : ""} aria-current={i === current ? "step" : undefined}>
                {t(s.labelKey) /* finished steps get their ✓ from the CSS */}
                {i < current && <span className="sr-only">{t("recording.result.stepDone")}</span>}
              </li>
            ))}
          </ol>
          {/* role="status": a screen reader says each new step, without moving there */}
          <div className="live-status" role="status">
            <span className="spinner" aria-hidden="true" />
            <span>
              {/* No progress yet: the one job queue is busy with another scan. */}
              {/* the server's own words (English, lang: WCAG 3.1.2) */}
              {progress?.message ? <span lang={SERVER_LANGUAGE}>{progress.message}</span> : scan ? t("recording.result.waiting") : t("recording.starting")}
              {progress?.preview && t("recording.result.preview", { frames: progress.preview.num_frames, points: progress.preview.num_points.toLocaleString(locale) })}
            </span>
          </div>
        </>
      ) : scan.status === "ok" ? (
        <p>
          <strong>{t("recording.result.ready")}</strong> {t("recording.result.readyText", { placed: scan.num_registered, frames: scan.num_frames, points: scan.num_points.toLocaleString(locale) })}
        </p>
      ) : (
        <div>
          <p className="error" role="alert" lang={SERVER_LANGUAGE}>{scan.error?.message}</p>
          <p className="muted" lang={SERVER_LANGUAGE}>{scan.error?.hint}</p>
        </div>
      )}
      {scan && <KeepScan key={scan.id} scan={scan} entry={entry} building={building} comparable={usable} />}
      {usable && <Preview scan={scan} />}
      {phase === "done" && (
        <div className="live-controls">
          {scan.status === "incomplete" && onScanMore && (
            <button className="button" onClick={onScanMore}>
              {t("recording.result.scanMore")}
            </button>
          )}
          <button className="button secondary" onClick={onRestart}>
            {t("nav.newScan")}
          </button>
        </div>
      )}
    </div>
  );
}

// Where the scan is in My scans, with "Rename" and "Compare with an earlier scan". It was saved
// when the server created it; only a scan opened by its link (another device) is not listed, and
// is offered "Add to My scans". A failed scan can be renamed but not compared.
function KeepScan({ scan, entry, building, comparable }) {
  const t = useT();
  const [kept, setKept] = useState(() => findScan(scan.id));
  const stored = kept && isStored(scan.id);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState(null);
  const [comparing, setComparing] = useState(false);
  const earlier = comparableScans().some((s) => s.id !== scan.id);

  // Its status in My scans follows the polling here (the compare picker shows it).
  const listed = Boolean(kept);
  useEffect(() => {
    if (listed) refreshScan(scan);
  }, [listed, scan]);

  function add() {
    setAdding(true);
    setError(null);
    saveScan(scan.id, entry ?? {})
      .then(setKept)
      .catch(setError)
      .finally(() => setAdding(false));
  }

  return (
    <>
      {kept ? (
        <div className="saved-row">
          <p className="muted">
            {t("recording.kept.savedIn")} <Link to={`/scans/${scan.id}`}>{t("nav.myScans")}</Link> {t("recording.kept.as")} {t("recording.kept.quoteOpen")}<strong className="saved-name">{scanName(kept)}</strong>{t("recording.kept.quoteClose")}
            {building ? t("recording.kept.building") : t("recording.kept.done")}
          </p>
          <RenameScan name={scanName(kept)} onRename={(name) => setKept(renameScan(scan.id, name) ?? kept)} />
        </div>
      ) : (
        <p className="muted">{t("recording.kept.notListed")}</p>
      )}
      {kept && !stored && <UnstoredWarning id={scan.id} />}
      {!comparing && (
        <div className="compare-ask-buttons">
          {!kept && (
            <button className="button" onClick={add} disabled={adding}>
              {adding ? t("recording.kept.adding") : t("recording.kept.add")}
            </button>
          )}
          {comparable && (
            <button className="button secondary" onClick={() => setComparing(true)} disabled={!earlier} title={earlier ? undefined : t("recording.kept.noEarlier")}>
              {t("recording.kept.compare")}
            </button>
          )}
        </div>
      )}
      {error && (
        <p className="error" role="alert">
          {t.parts("recording.kept.addFailed", { message: <span lang={error.lang}>{error.message}</span> })} {error.hint && <span className="muted" lang={error.lang}>{error.hint}</span>}
        </p>
      )}
      {comparing && comparable && <ComparePicker after={scan.id} afterFields={entry} />}
    </>
  );
}

// "Rename": the button becomes a field with the name selected; Enter or "Done" keeps it, Escape
// leaves it. An empty name brings the default back. The focus goes into the field only because
// the person asked for it, and back to "Rename" afterwards.
function RenameScan({ name, onRename }) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(name);
  const field = useRef(null);
  const button = useRef(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (editing) {
      field.current?.focus();
      field.current?.select();
    } else if (wasEditing.current) button.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  if (!editing) {
    return (
      <button ref={button} type="button" className="button secondary small" onClick={() => (setDraft(name), setEditing(true))} aria-label={t("recording.rename.label", { name })}>
        {t("common.rename")}
      </button>
    );
  }
  return (
    <form
      className="rename-form saved-rename"
      onSubmit={(event) => {
        event.preventDefault();
        onRename(draft);
        setEditing(false);
      }}
    >
      <label>
        <span className="sr-only">{t("recording.name")}</span>
        <input
          ref={field}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => event.key === "Escape" && setEditing(false)}
          placeholder={t("recording.rename.placeholder")}
          maxLength={80}
          autoComplete="off"
          enterKeyHint="done"
        />
      </label>
      <button className="button small">{t("recording.rename.done")}</button>
    </form>
  );
}

function Preview({ scan }) {
  const t = useT();
  return (
    <Suspense fallback={<div className="preview preview-empty">{t("recording.result.loadingPreview")}</div>}>
      <ProgressivePreview scanId={scan.id} version={scan.preview?.version ?? 0} />
    </Suspense>
  );
}

// The finished scan's zip, named as in My scans and dated.
function downloadFile(id, entry) {
  return { id, label: translate("recording.download.scan"), name: `${scanName(entry)}${dayOf(entry.createdAt ?? new Date().toISOString())}` };
}
