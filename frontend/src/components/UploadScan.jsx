import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { get } from "../api/http";
import { findScan, saveScan, scanName } from "../api/library";
import { bundleScanName, checkBundle, uploadBundle } from "../api/scans";
import Reveal from "./Reveal";
import { translate, useLocale, useT } from "../i18n";

// Upload on My scans: a scan's zip ("Download scan" on a scan's page) back in, as a new scan in
// this browser's library. Three pieces, all driven by useScanImport():
//   UploadScanButton  the button next to "New scan" (a file picker for .zip)
//   UploadScanStatus  the panel under the header: checking, progress, done, or what is wrong
//   dropProps         a .zip dropped anywhere on the list does the same
// The zip is looked at here first (api/scans.js checkBundle: .zip, size, a scan's files), so a
// wrong file is refused at once instead of after a long upload; the server checks it all again.
// A scan that is already in My scans (the same id in its bundle.json) is not uploaded twice:
// the panel offers to open it, or to import a copy anyway.

const BUSY = ["checking", "uploading", "unpacking"];

export function useScanImport(onImported) {
  const [state, setState] = useState({ phase: "idle" });
  const [dragging, setDragging] = useState(false);
  const job = useRef(null);
  const input = useRef(null); // the file input of UploadScanButton
  const busy = useRef(false);
  busy.current = BUSY.includes(state.phase);

  useEffect(() => () => job.current?.cancel(), []); // leaving the page stops the upload

  const send = useCallback(
    async (file, manifest) => {
      setState({ phase: "uploading", file, sent: 0, total: file.size });
      const upload = uploadBundle(file, {
        onProgress: (sent, total) => setState((s) => (s.phase === "uploading" ? { ...s, sent, total } : s)),
        onSent: () => setState((s) => ({ ...s, phase: "unpacking" })),
      });
      job.current = upload;
      try {
        const scan = await upload.done;
        const entry = await saveScan(scan.id, { mode: scan.mode, name: bundleScanName(scan.name ?? manifest?.name, file.name) ?? undefined });
        setState({ phase: "done", file, entry, scan });
        onImported?.(entry);
      } catch (error) {
        setState(error.code === "cancelled" ? { phase: "idle" } : { phase: "error", file, error });
      } finally {
        job.current = null;
      }
    },
    [onImported],
  );

  const choose = useCallback(
    async (file) => {
      if (!file || busy.current) return;
      setState({ phase: "checking", file });
      const { manifest, error } = await checkBundle(file);
      if (error) return setState({ phase: "error", file, error });
      const existing = manifest?.scan_id ? findScan(manifest.scan_id) : null;
      if (existing && (await stillThere(existing.id))) return setState({ phase: "duplicate", file, manifest, existing });
      send(file, manifest);
    },
    [send],
  );

  // Drag and drop onto the page. Entering a child fires dragenter before the parent's dragleave,
  // so a count says whether the file is still over the page.
  const depth = useRef(0);
  const hasFile = (event) => Array.from(event.dataTransfer?.types ?? []).includes("Files");
  const dropProps = {
    onDragEnter: (event) => {
      if (!hasFile(event)) return;
      event.preventDefault();
      depth.current++;
      setDragging(true);
    },
    onDragOver: (event) => {
      if (!hasFile(event)) return;
      event.preventDefault(); // allows the drop
      event.dataTransfer.dropEffect = busy.current ? "none" : "copy";
    },
    onDragLeave: (event) => {
      if (!hasFile(event)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (depth.current === 0) setDragging(false);
    },
    onDrop: (event) => {
      if (!hasFile(event)) return;
      event.preventDefault(); // the browser would open the file
      depth.current = 0;
      setDragging(false);
      choose(event.dataTransfer.files[0]);
    },
  };

  return {
    state,
    dragging,
    busy: busy.current,
    choose,
    input,
    openPicker: () => !busy.current && input.current?.click(),
    dropProps,
    copy: () => send(state.file, state.manifest),
    cancel: () => job.current?.cancel(),
    dismiss: () => setState({ phase: "idle" }),
  };
}

// Whether a scan in the library still exists on the server (if unsure: yes).
const stillThere = (id) => get(`/api/scans/${id}`).then(() => true, (error) => error.status !== 404);

// The button. The file input is hidden; the button opens it. While a zip is on its way the
// button stays focusable (aria-disabled, not disabled), so keyboard focus is not lost.
export function UploadScanButton({ importer }) {
  const t = useT();
  return (
    <>
      <input
        ref={importer.input}
        type="file"
        accept=".zip,application/zip,application/x-zip-compressed"
        hidden
        onChange={(event) => {
          importer.choose(event.target.files[0]);
          event.target.value = ""; // the same file can be chosen again
        }}
      />
      <button
        type="button"
        className="button secondary scan-import-button"
        aria-disabled={importer.busy || undefined}
        onClick={importer.openPicker}
        aria-label={t("scans.upload.label")}
        title={t("scans.upload.title")}
      >
        <UploadIcon />
        <span className="scan-import-button-label">{t("mode.upload")}</span>
      </button>
    </>
  );
}

// The panel under the header, and two live regions that are always there, so a screen reader
// hears each step (role="status") and every error (role="alert") as it happens.
export function UploadScanStatus({ importer }) {
  const t = useT();
  const { state, dragging } = importer;
  const file = state.file?.name;
  const [said, alarm] = announcement(state);
  return (
    <>
      <p className="sr-only" role="status">
        {said}
      </p>
      <p className="sr-only" role="alert">
        {alarm}
      </p>
      {/* Unfolds when there is something to say, folds away when dismissed; each new step fades
          in (keyed by the step). */}
      <Reveal show={dragging || state.phase !== "idle"}>
        {dragging ? (
          <div className="scan-import-panel scan-import-drop">
            <p>{t("scans.upload.drop")}</p>
          </div>
        ) : (
          <Panel key={state.phase} state={state} file={file} importer={importer} />
        )}
      </Reveal>
    </>
  );
}

function Panel({ state, file, importer }) {
  const t = useT();
  const locale = useLocale();
  switch (state.phase) {
    case "checking":
      return (
        <div className="scan-import-panel">
          <p className="scan-import-title">{t("scans.upload.checking", { file })}</p>
        </div>
      );
    case "uploading": {
      const percent = state.total ? (100 * state.sent) / state.total : 0;
      return (
        <div className="scan-import-panel">
          <div className="scan-import-row">
            <p className="scan-import-title">{t("scans.upload.uploading", { file })}</p>
            <button type="button" className="link-button" onClick={importer.cancel}>
              {t("common.cancel")}
            </button>
          </div>
          <Bar label={t("scans.upload.uploading", { file })} percent={percent} />
          <p className="muted scan-import-detail">
            {t("scans.upload.progress", { sent: megabytes(state.sent), total: megabytes(state.total), percent: Math.floor(percent) })}
          </p>
        </div>
      );
    }
    case "unpacking":
      return (
        <div className="scan-import-panel">
          <p className="scan-import-title">{t("scans.upload.unpacking")}</p>
          <Bar label={t("scans.upload.unpackingLabel")} busy />
          <p className="muted scan-import-detail">{t("scans.upload.unpackingDetail", { file })}</p>
        </div>
      );
    case "done": {
      const { entry, scan } = state;
      return (
        <div className="scan-import-panel">
          <div className="scan-import-row">
            <p className="scan-import-title">
              {t("scans.upload.added", { name: scanName(entry) })}
            </p>
            <Dismiss onClick={importer.dismiss} />
          </div>
          <p className="muted scan-import-detail">
            {details(scan, locale)} {t("scans.upload.atTop")}
          </p>
          <div className="scan-import-actions">
            <Link to={`/scans/${entry.id}`} className="button secondary scan-import-action">
              {t("scans.upload.open")}
            </Link>
          </div>
        </div>
      );
    }
    case "duplicate":
      return (
        <div className="scan-import-panel">
          <div className="scan-import-row">
            <p className="scan-import-title">{t("scans.upload.duplicate", { name: scanName(state.existing) })}</p>
            <Dismiss onClick={importer.dismiss} />
          </div>
          <p className="muted scan-import-detail">{t("scans.upload.duplicateDetail", { file })}</p>
          <div className="scan-import-actions">
            <Link to={`/scans/${state.existing.id}`} className="button secondary scan-import-action">
              {t("scans.upload.open")}
            </Link>
            <button type="button" className="link-button" onClick={importer.copy}>
              {t("scans.upload.copy")}
            </button>
          </div>
        </div>
      );
    case "error":
      return (
        <div className="scan-import-panel scan-import-error">
          <div className="scan-import-row">
            <p className="scan-import-title">{t("scans.upload.failed", { file })}</p>
            <Dismiss onClick={importer.dismiss} />
          </div>
          <p>{state.error.message}</p>
          {state.error.hint && <p className="muted scan-import-detail">{state.error.hint}</p>}
          <div className="scan-import-actions">
            <button type="button" className="button secondary scan-import-action" onClick={importer.openPicker}>
              {t("scans.upload.another")}
            </button>
          </div>
        </div>
      );
    default:
      return null;
  }
}

function announcement(state) {
  const file = state.file?.name;
  switch (state.phase) {
    case "checking":
      return [translate("scans.upload.srChecking", { file }), ""];
    case "uploading":
      return [translate("scans.upload.srUploading", { file }), ""];
    case "unpacking":
      return [translate("scans.upload.srUnpacking"), ""];
    case "done":
      return [translate("scans.upload.srAdded", { name: scanName(state.entry) }), ""];
    case "duplicate":
      return [translate("scans.upload.srDuplicate", { name: scanName(state.existing) }), ""];
    case "error":
      return ["", translate("scans.upload.srFailed", { file, message: state.error.message, hint: state.error.hint ?? "" })];
    default:
      return ["", ""];
  }
}

// "AR scan · 321 frames · 90,420 points." from the imported scan.
function details(scan, locale) {
  const parts = [translate("scans.modeScan", { mode: scan.mode }), translate(scan.num_frames === 1 ? "scans.frames.one" : "scans.frames.other", { count: scan.num_frames })];
  if (scan.status === "ok") parts.push(translate("scans.points", { count: scan.num_points.toLocaleString(locale) }));
  else parts.push(translate(scan.status === "incomplete" ? "scans.status.incomplete" : "scans.status.failed"));
  return `${parts.join(" · ")}.`;
}

const megabytes = (bytes) => `${(bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB`;

function Bar({ label, percent = 0, busy = false }) {
  return (
    <div
      className={`scan-import-track ${busy ? "busy" : ""}`}
      role="progressbar"
      aria-label={label}
      aria-valuemin={busy ? undefined : 0}
      aria-valuemax={busy ? undefined : 100}
      aria-valuenow={busy ? undefined : Math.round(percent)}
    >
      <div className="scan-import-fill" style={busy ? undefined : { width: `${percent}%` }} />
    </div>
  );
}

function Dismiss({ onClick }) {
  const t = useT();
  return (
    <button type="button" className="scan-import-dismiss" onClick={onClick} aria-label={t("common.close")}>
      <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
        <path d="M3 3l8 8M11 3l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
    </button>
  );
}

function UploadIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 15.5V4.5M7 9l5-5 5 5M5 19.5h14" />
    </svg>
  );
}
