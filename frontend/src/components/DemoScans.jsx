import { useCallback, useEffect, useRef, useState } from "react";
import { addDemoScans } from "../api/demoScans";
import { showExamples } from "../api/examples";
import { DemoScansIcon } from "./Icons";
import Reveal from "./Reveal";
import { translate, useT } from "../i18n";

// "Add demo scans" on My scans (api/demoScans.js): three scans of the example rooms put in My
// scans as real scans, to try comparing without recording a room; and the built-in example rooms
// (api/examples.js), listed under Comparisons from then on. Two pieces, driven by
// useDemoScans():
//   AddDemoScansButton  the button: in the empty Scans tab, and as a link under a list that is
//                       missing some of them
//   DemoScansStatus     the panel under the header (as the zip upload's, UploadScan.jsx):
//                       progress, then how to compare them, or what went wrong
// `onAdded()` when the examples are on (at once) and after the demo scans are in My scans: the
// list loads again.

export function useDemoScans(onAdded) {
  const [state, setState] = useState({ phase: "idle" });
  const alive = useRef(true);
  // Leaving My scans while they go up: they still go up, but this page no longer shows it.
  useEffect(() => {
    alive.current = true; // again after React's development double mount
    return () => void (alive.current = false);
  }, []);

  const start = useCallback(async () => {
    if (state.phase === "adding") return;
    setState({ phase: "adding", index: 0, total: 0, sent: 0, size: 0 });
    showExamples(); // these need no server: listed at once, while the demo scans go up
    onAdded?.();
    try {
      const added = await addDemoScans({ onProgress: (progress) => alive.current && setState({ phase: "adding", ...progress }) });
      if (!alive.current) return;
      setState({ phase: "done", added: added.length });
      onAdded?.();
    } catch (error) {
      if (alive.current) setState({ phase: "error", error });
      onAdded?.(); // some may be in already
    }
  }, [state.phase, onAdded]);

  return { state, busy: state.phase === "adding", start, dismiss: () => setState({ phase: "idle" }) };
}

// `link`: a text link (under the list) instead of a button (the empty tab). It uploads the three
// demo scans and turns the example comparisons on; "Add example comparisons" (ScanList.jsx) only
// turns those on.
export function AddDemoScansButton({ demo, link = false }) {
  const t = useT();
  return (
    <button
      type="button"
      className={link ? "link-button with-icon" : "button secondary demo-scans-button"}
      aria-disabled={demo.busy || undefined}
      onClick={() => !demo.busy && demo.start()}
    >
      <DemoScansIcon />
      {demo.busy ? t("scans.demo.adding") : t("scans.demo.add")}
    </button>
  );
}

export function DemoScansStatus({ demo }) {
  const t = useT();
  const { state } = demo;
  return (
    <>
      <p className="sr-only" role="status">
        {state.phase === "adding" ? t("scans.demo.addingSr") : state.phase === "done" ? doneText(state.added) : ""}
      </p>
      <p className="sr-only" role="alert">
        {state.phase === "error" ? t("scans.demo.failedSr", { message: state.error.message }) : ""}
      </p>
      <Reveal show={state.phase !== "idle"}>
        <Panel key={state.phase} state={state} demo={demo} />
      </Reveal>
    </>
  );
}

const doneText = (added) => translate(added === 0 ? "scans.demo.already" : added === 1 ? "scans.demo.added.one" : "scans.demo.added.other", { count: added });

function Panel({ state, demo }) {
  const t = useT();
  switch (state.phase) {
    case "adding": {
      const percent = state.total ? (100 * (state.index + (state.size ? state.sent / state.size : 0))) / state.total : 0;
      return (
        <div className="scan-import-panel">
          <p className="scan-import-title">{state.total ? t("scans.demo.addingStep", { index: state.index + 1, total: state.total }) : t("scans.demo.adding")}</p>
          <div className="scan-import-track" role="progressbar" aria-label={t("scans.demo.progressLabel")} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(percent)}>
            <div className="scan-import-fill" style={{ width: `${percent}%` }} />
          </div>
          {state.name && <p className="muted scan-import-detail">{state.name}</p>}
        </div>
      );
    }
    case "done":
      return (
        <div className="scan-import-panel">
          <div className="scan-import-row">
            <p className="scan-import-title">{doneText(state.added)}</p>
            <Dismiss onClick={demo.dismiss} />
          </div>
          <p className="muted scan-import-detail">
            <span className="hint-fine">{t("scans.demo.hintFine")}</span>
            <span className="hint-coarse">{t("scans.demo.hintCoarse")}</span> {t("scans.demo.examples")}
          </p>
        </div>
      );
    case "error":
      return (
        <div className="scan-import-panel scan-import-error">
          <div className="scan-import-row">
            <p className="scan-import-title">{t("scans.demo.failed")}</p>
            <Dismiss onClick={demo.dismiss} />
          </div>
          <p>{state.error.message}</p>
          {state.error.hint && <p className="muted scan-import-detail">{state.error.hint}</p>}
          <div className="scan-import-actions">
            <button type="button" className="button secondary scan-import-action" onClick={demo.start}>
              {t("common.retry")}
            </button>
          </div>
        </div>
      );
    default:
      return null;
  }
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
