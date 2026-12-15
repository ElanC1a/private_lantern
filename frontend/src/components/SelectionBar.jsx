import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { comparePair, pairOfChosen } from "../api/library";
import { trashMany } from "../api/trash";
import { usePresence } from "../utils/motion";
import { scanBundleUrl, downloadsOf } from "../api/scans";
import { startDownloads, startsOneDownload } from "./DownloadScan";
import { ArrowDownIcon, ArrowUpIcon, CloseIcon, DownloadArrowIcon, SelectAllIcon, TrashIcon } from "./Icons";
import { translate, useT } from "../i18n";

// The bar on My scans while scans are being chosen (a long press on a card, Ctrl+click or a card's
// checkbox start it): docked at the bottom edge of the screen, it slides up when the choosing
// starts and back down when it ends (motion.css). How many are ticked, "Select all", "Compare" for
// two scans, "Delete 3" for all of them at once and "Cancel" (×), which ends the choosing.
// Delete asks once, in place, like a card's own Delete (DeleteScan.jsx); confirming hides them all
// and shows ONE "Deleted 3 scans. Undo" bar (api/trash.js trashMany).
// Compare starts a comparison of the two ticked scans, the older one before, as dropping one onto
// the other does (api/library.js pairOfChosen and comparePair, as ComparePicker.jsx). It can be pressed
// only with exactly two of your own scans ticked; otherwise a short line says why. A problem the
// server finds shows in place, as in the picker. Once it can be pressed it is the one filled button.
// Download starts each ticked scan's own zip (one file per scan, the scan's page's download:
// DownloadScan.jsx), one after the other; a comparison brings its two scans, each its own zip, as
// on its page. Built-in examples have no files on the server: they are left out, and a line says so.
// On a phone the actions but Compare are icons, their words kept as their names (App.css).
//
// `shown`: whether scans are being chosen. `chosen`: the ticked scans, in the order of the list.
// `canCompare`: whether the bar offers Compare at all (not on the Comparisons tab, where only
// comparisons and example rooms are listed: nothing there can be compared).
// `moveLimits`: with one entry ticked, { up, down }: whether it can move that way; the bar then
// offers Move up and Move down (onMove(-1 | 1)), the way to reorder without dragging (WCAG 2.5.7)
// and on a touch screen. Null otherwise.
// `total`: how many the list shows. onSelectAll() ticks everything shown; onCancel() ends the
// choosing; onDeleted() right after confirming, onCompared(pair) once the comparison is in My
// scans (My scans then stops choosing).
export default function SelectionBar({ shown, chosen, ...props }) {
  const box = useRef(null);
  const { mounted, leaving } = usePresence(shown, box);
  // While it slides away it keeps showing what was chosen, not "0 selected".
  const last = useRef(chosen);
  if (shown) last.current = chosen;
  // Its height (it changes as it wraps on a phone or asks its question), for the room the page
  // keeps for it at its bottom and for html's scroll-padding-bottom, which scrolls a control the
  // keyboard moves to clear of it (App.css --selection-bar-space; WCAG 2.4.11). On <html>, which
  // the scroll padding is set on.
  useLayoutEffect(() => {
    const bar = box.current;
    const root = document.documentElement;
    if (!bar || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => root.style.setProperty("--selection-bar-space", `${bar.offsetHeight}px`));
    observer.observe(bar);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--selection-bar-space");
    };
  }, [mounted]);
  if (!mounted) return null;
  return <Bar box={box} leaving={leaving} chosen={shown ? chosen : last.current} {...props} />;
}

function Bar({ box, leaving, chosen, total, canCompare = true, moveLimits = null, onMove, onSelectAll, onCancel, onDeleted, onCompared }) {
  const t = useT();
  const n = chosen.length;
  const pair = pairOfChosen(chosen);
  const reasonId = useId();
  const sizeId = useId();
  const [comparing, setComparing] = useState(false);
  const [compareError, setCompareError] = useState(null);
  // Download: { phase: "starting" | "started", files, one } once pressed (one: only the first
  // starts by itself, iOS), for the scans ticked then.
  const [download, setDownload] = useState(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => void (alive.current = false);
  }, []);
  // A new tick or untick: the error (and what Download did) was about the scans ticked before.
  const chosenIds = chosen.map((scan) => scan.id).join(" ");
  useEffect(() => {
    setCompareError(null);
    setDownload(null);
  }, [chosenIds]);
  const [asked, setAsked] = useState(false);
  const asking = asked && n > 0; // the last scan was unticked meanwhile: nothing left to ask about
  const questionId = useId();
  const trigger = useRef(null);
  const cancel = useRef(null);
  const returnFocus = useRef(false);

  // The question appears: the keyboard goes to "Cancel", the safe answer. Cancel: back to "Delete".
  useEffect(() => {
    if (asking) cancel.current?.focus();
    else if (returnFocus.current) trigger.current?.focus();
    returnFocus.current = false;
  }, [asking]);

  function back() {
    returnFocus.current = true;
    setAsked(false);
  }

  function confirm() {
    trashMany(chosen);
    onDeleted();
  }

  async function compare() {
    setComparing(true);
    setCompareError(null);
    try {
      onCompared(await comparePair(pair.name, pair.before, pair.after));
    } catch (err) {
      setCompareError(err);
      setComparing(false);
    }
  }

  // Each scan's own zip (api/scans.js downloadsOf), one after the other. Where the browser starts
  // only the first by itself (iOS), the others are listed as links to tap.
  const downloads = downloadsOf(chosen);
  const zips = downloads.files.length;
  const skipped = downloads.skipped.examples + downloads.skipped.processing;
  async function startDownload() {
    if (!zips || download?.phase === "starting") return;
    const one = zips > 1 && startsOneDownload();
    const files = downloads.files;
    setDownload({ phase: "starting", files, one });
    await startDownloads(files, { only: one ? 1 : files.length });
    if (alive.current) setDownload((now) => (now?.files === files ? { ...now, phase: "started" } : now));
  }

  // Escape answers "Cancel", and stops there: it does not also leave the choosing (ScanList.jsx).
  function onKeyDown(event) {
    if (event.key !== "Escape") return;
    event.stopPropagation();
    back();
  }

  // The lines under the buttons: why Compare cannot be pressed, and what Download does (its size,
  // before it is pressed; what it started, after) or why some ticked ones have nothing to download.
  const compareReason = canCompare && pair.reason && n > 0 ? pair.reason : null;
  const downloadNote = n === 0 ? null : download ? downloadStatus(download) : zips === 0 ? t(downloads.skipped.examples ? "scans.selection.downloadNoneExamples" : "scans.selection.downloadNoneProcessing") : `${skipped > 0 ? `${skippedText(downloads.skipped)} ` : ""}${t("scans.selection.downloadSize")}`;

  const all = total > 0 && n === total;
  return (
    <div ref={box} className="selection-bar" role="group" aria-label={t("scans.selection.label")} data-leaving={leaving ? "" : undefined} inert={leaving}>
      {/* The way out first, by the count it ends. */}
      <button type="button" className="icon-button selection-cancel" onClick={onCancel} aria-label={t("scans.selection.cancel")} title={t("common.cancel")}>
        <CloseIcon />
      </button>
      {/* aria-live: a screen reader says the new number after each tick */}
      <p className="selection-count" aria-live="polite">
        {t("scans.selection.count", { count: n })}
      </p>
      {/* On a phone the actions are icons (their words stay their names, and a tooltip): see App.css. */}
      <button type="button" className="button secondary small selection-tool" onClick={onSelectAll} disabled={all} title={t("scans.selection.selectAll")}>
        <SelectAllIcon />
        <span className="selection-label">{t("scans.selection.selectAll")}</span>
      </button>
      {!asking && (
        <div className="selection-actions">
          {moveLimits && (
            // aria-disabled, not disabled: the keyboard stays on the button at the top or bottom.
            <div className="selection-move" role="group" aria-label={t("scans.selection.move", { name: chosen[0].name })}>
              <button type="button" className="button secondary small selection-tool" aria-disabled={!moveLimits.up || undefined} onClick={() => moveLimits.up && onMove(-1)} title={t("scans.selection.moveUp")}>
                <ArrowUpIcon />
                <span className="selection-label">{t("scans.selection.moveUp")}</span>
              </button>
              <button type="button" className="button secondary small selection-tool" aria-disabled={!moveLimits.down || undefined} onClick={() => moveLimits.down && onMove(1)} title={t("scans.selection.moveDown")}>
                <ArrowDownIcon />
                <span className="selection-label">{t("scans.selection.moveDown")}</span>
              </button>
            </div>
          )}
          {/* aria-disabled: with nothing to download it still says why (aria-describedby). */}
          <button
            type="button"
            className="button secondary small selection-tool selection-download"
            onClick={startDownload}
            aria-disabled={zips === 0 || download?.phase === "starting" || undefined}
            aria-describedby={downloadNote ? sizeId : undefined}
            title={t("scans.selection.downloadTitle")}
          >
            <DownloadArrowIcon />
            <span className="selection-label">{t("scans.selection.download")}</span>
          </button>
          <button ref={trigger} type="button" className="button secondary small selection-tool selection-delete" onClick={() => setAsked(true)} disabled={n === 0} title={t("scans.selection.delete", { count: n })}>
            <TrashIcon />
            <span className="selection-label">{t("scans.selection.delete", { count: n })}</span>
            <span className="selection-badge" aria-hidden="true">
              {n}
            </span>
          </button>
          {canCompare && (
            // The one filled button once two scans can be compared. aria-describedby: why it
            // cannot be pressed, read out with the button.
            <button type="button" className={`button small selection-compare ${pair.before ? "" : "secondary"}`} onClick={compare} disabled={!pair.before || comparing} aria-describedby={compareReason ? reasonId : undefined}>
              {comparing ? t("scans.selection.starting") : pair.before ? <>{t("scans.selection.compare")}<span className="sr-only">{t("scans.selection.compareTwo")}</span></> : t("scans.selection.compare")}
            </button>
          )}
        </div>
      )}
      {asking && (
        <div className="delete-scan-confirm selection-confirm" role="group" aria-labelledby={questionId} onKeyDown={onKeyDown}>
          <p id={questionId}>
            {question(chosen)} <span className="muted">{whatHappens(chosen)}</span>
          </p>
          <div className="delete-scan-buttons">
            <button type="button" className="button" onClick={confirm}>
              {t("common.delete")}
            </button>
            <button ref={cancel} type="button" className="button secondary" onClick={back}>
              {t("common.cancel")}
            </button>
          </div>
        </div>
      )}
      {/* Nothing ticked: no line, Delete cannot be pressed either. */}
      {!asking && (compareReason || downloadNote) && (
        <p className="muted selection-note">
          {compareReason && <span id={reasonId}>{compareReason}</span>}
          {compareReason && downloadNote && " "}
          {downloadNote && <span id={sizeId}>{downloadNote}</span>}
        </p>
      )}
      {/* What Download started, read out (the line above shows it): on the page from the start. */}
      <p className="sr-only" role="status">
        {download ? downloadStatus(download) : ""}
      </p>
      {!asking && download?.one && (
        <ul className="selection-download-list" aria-label={t("scans.selection.downloadEach")}>
          {download.files.map((f) => (
            <li key={f.id}>
              <a href={scanBundleUrl(f.id, f.name)} download>
                {f.name}.zip
              </a>
            </li>
          ))}
        </ul>
      )}
      {!asking && compareError && (
        <p className="error selection-note" role="alert">
          {compareError.message} {compareError.hint && <span className="muted">{compareError.hint}</span>}
        </p>
      )}
    </div>
  );
}

// What Download is doing or did, in a line: "Downloading 3 scans…", "Started 3 downloads." (one
// zip each), or on iOS that only the first started and the others are links below.
function downloadStatus({ phase, files, one }) {
  const what = count(files.length, "scan");
  if (phase === "starting") return translate("scans.selection.downloading", { what });
  if (one) return translate("scans.selection.downloadOneStarted");
  return translate(files.length === 1 ? "scans.selection.downloadStartedOne" : "scans.selection.downloadStarted", { count: files.length });
}

// "The example rooms have no files to download." / "1 is still processing." before the size.
function skippedText({ examples, processing }) {
  return [examples && translate("scans.selection.downloadSkipsExamples", { count: examples }), processing && translate("scans.selection.downloadSkipsProcessing", { count: processing })].filter(Boolean).join(" ");
}

// "1 scan", "3 scans" (`word`: scan, comparison or example).
const count = (n, word) => translate(`scans.count.${word}.${n === 1 ? "one" : "other"}`, { count: n });

// The three kinds of things on My scans, counted. Only your own scans are really deleted (on the
// server); a comparison or a built-in example is just taken off the list.
function kinds(scans) {
  const examples = scans.filter((scan) => scan.example).length;
  const own = scans.filter((scan) => !scan.example && scan.kind === "single").length;
  return { own, examples, comparisons: scans.length - own - examples };
}

// "Delete 3 scans?", "Remove 2 comparisons from My scans?", or for a mix "Delete the 3 selected?"
function question(scans) {
  const n = scans.length;
  const { own, examples, comparisons } = kinds(scans);
  if (own === n) return translate("scans.selection.askDelete", { what: count(n, "scan") });
  if (own > 0) return translate("scans.selection.askDeleteMixed", { count: n });
  return translate("scans.selection.askRemove", { what: count(n, examples === n ? "example" : comparisons === n ? "comparison" : "scan") });
}

// The muted note after the question: what confirming does to each kind that was chosen.
function whatHappens(scans) {
  const n = scans.length;
  const { own, examples, comparisons } = kinds(scans);
  const undo = translate("scans.undoHint");
  if (own === n) return `${translate(n === 1 ? "scans.selection.ownOne" : "scans.selection.ownOther")} ${undo}`;
  if (own === 0) return `${translate(n === 1 ? "scans.selection.listOne" : "scans.selection.listOther")} ${undo}`;
  const parts = [comparisons > 0 && count(comparisons, "comparison"), examples > 0 && count(examples, "example")].filter(Boolean);
  const others = parts.length === 2 ? translate("scans.and", { a: parts[0], b: parts[1] }) : parts[0];
  const deleted = translate(own === 1 ? "scans.selection.mixedOwnOne" : "scans.selection.mixedOwnOther", { what: count(own, "scan") });
  const listed = translate(n - own === 1 ? "scans.selection.mixedListOne" : "scans.selection.mixedListOther", { what: others });
  return `${deleted} ${listed} ${undo}`;
}
