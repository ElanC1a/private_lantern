import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { findPair, isSaved, renamePair, renameScan } from "../api/library";
import { renameExample } from "../api/names";
import { useArriving, useExit } from "../utils/motion";
import { getWarning } from "../utils/warning";
import DeleteScan from "./DeleteScan";
import { PencilIcon } from "./Icons";
import WarningBadge from "./WarningBadge";
import { useLocale, useT } from "../i18n";

function formatDate(iso, locale) {
  return new Date(iso).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
}

function formatDuration(seconds) {
  return `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}`;
}

function formatSize(mb) {
  return mb >= 1000 ? `${(mb / 1000).toFixed(1)} GB` : `${mb} MB`;
}

// A coloured bar showing how far the scan got. The colour comes from the CSS class
// (scan-progress-processing / -ready / -incomplete / -failed), see App.css.
// `badge`, if given, is shown above the bar instead of the step text (used by the list view).
// Only a scan in progress has a progressbar, named by its step ("Building the 3D model, 45%");
// the bar of a finished or stopped one is only its colour (aria-hidden): its words say it all.
// The sheen over a moving bar runs a few times, again whenever the step changes (keyed by it,
// motion.css), and stops: never a shimmer without end (WCAG 2.2.2).
function ScanProgress({ scan, badge }) {
  const t = useT();
  const { status, progress } = scan;
  const percent = status === "processing" ? (progress?.percent ?? 0) : status === "ready" ? 100 : (progress?.percent ?? 100);
  const text = {
    processing: progress?.step ?? t("scans.card.waiting"),
    ready: t("scans.card.done"),
    incomplete: t("scans.card.incomplete"),
    failed: t("scans.card.failed"),
  }[status];
  if (!text) return null;
  const moving = status === "processing";

  return (
    <div className={`scan-progress scan-progress-${status}`}>
      <div className="scan-progress-label">
        {badge ?? <span>{text}</span>}
        <span className="scan-progress-percent">{Math.round(percent)}%</span>
      </div>
      <div className="scan-progress-track" {...(moving ? { role: "progressbar", "aria-valuenow": Math.round(percent), "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": text } : { "aria-hidden": true })}>
        <div className="scan-progress-fill" style={{ width: `${percent}%` }}>
          {moving && <span key={text} className="scan-progress-sheen" />}
        </div>
      </div>
    </div>
  );
}

// The card's name as a text field, while it is being renamed. Enter or "Done" keeps the new name
// (onDone), Escape leaves the old one (onCancel). An empty name brings the default name back.
function NameField({ name, onDone, onCancel }) {
  const t = useT();
  const [draft, setDraft] = useState(name);
  const field = useRef(null);
  // The field appears: the keyboard goes to it, with the old name selected, ready to be typed over.
  useEffect(() => {
    field.current.focus();
    field.current.select();
  }, []);

  return (
    <form
      className="scan-card-rename"
      onSubmit={(event) => {
        event.preventDefault();
        onDone(draft);
      }}
    >
      <label>
        <span className="sr-only">{t("scans.card.name")}</span>
        <input ref={field} value={draft} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => event.key === "Escape" && onCancel()} maxLength={80} enterKeyHint="done" autoComplete="off" />
      </label>
      <button className="button small">{t("scans.card.renameDone")}</button>
    </form>
  );
}

// One scan in the list. Clicking it opens /scans/<id>: the name is the link, stretched over the
// whole card (App.css), so the card holds a "Delete" button of its own, a trash can icon (an
// example's only takes it off the list).
// `deletable`: it has a "Delete" button (DeleteScan.jsx).
// `onRenamed`: it has a pencil ("Rename") next to its name too, which turns the name into a field (NameField above);
// onRenamed() is called after a new name is stored, so the list can load again and show it.
// `view` is how much it shows (chosen on My scans):
//   "full"    – everything: date, size, video length, changes, 3D model size, progress, error
//   "list"    – one row: name and date on the left; on the right the badge on top of the progress bar
// `selecting`: My scans is choosing several scans to delete together ("Select" there). The name is
// then the checkbox's label instead of a link, stretched over the card in the same way (App.css), so
// a click anywhere ticks the card and does not open the scan. The card looks the same either way
// (the same checkbox, Rename and Delete stay): ticking only fills the box and tints the card.
// `selected` is whether it is ticked, onSelect(id) asks My scans to tick or untick it.
// `leaving`: it was deleted and shrinks away (motion.css), out of reach at once; then `onGone`.
// Not choosing, the same checkbox sits quietly at its corner (App.css), for the mouse, a finger and
// the keyboard alike: ticking it starts the choosing with this card, as a long press or Ctrl+click
// on the card does (utils/cardGestures.js, which finds the cards by data-card-id).
// `fresh`: it was just made (a new comparison), and settles in so it is seen.
// Every card rises in as it comes (data-arriving, utils/motion.js useArriving), and only then.
export default function ScanCard({ scan, view = "full", deletable = false, onRenamed, selecting = false, selected = false, onSelect, leaving = false, onGone, fresh = false }) {
  const t = useT();
  const locale = useLocale();
  const card = useRef(null);
  // In the List view its row closes up from its height, measured once as it starts leaving.
  useLayoutEffect(() => {
    if (leaving && card.current) card.current.style.setProperty("--motion-height", `${card.current.offsetHeight}px`);
  }, [leaving]);
  useExit(card, leaving, () => onGone?.());
  // It rises in as it comes (motion.css), and only then: not again when a new order moves it.
  const arriving = useArriving(card);
  const { level } = getWarning(scan);
  const { before, after } = scan.recordings ?? {};
  const full = view === "full";
  const list = view === "list";
  const single = scan.kind === "single";

  // Renaming, as on the scan's own page (ScanViewer.jsx): a name is kept for a scan saved in this
  // browser, a comparison in My scans and a built-in example; anything else has nowhere to keep it.
  const renamable = Boolean(onRenamed) && (scan.example || (single ? isSaved(scan.id) : Boolean(findPair(scan.id))));
  const [editing, setEditing] = useState(false);
  // "Done" or Escape takes the field away: the keyboard focus goes back to "Rename".
  const renameButton = useRef(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (wasEditing.current && !editing) renameButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  // Choosing scans starts while a name is being typed: the field goes, the old name stays.
  // Started with this card's corner checkbox: the keyboard stays on its checkbox, now the card's.
  const picked = useRef(false);
  const selectBox = useRef(null);
  const boxId = useId(); // the name's label points at the checkbox
  useEffect(() => {
    if (selecting) setEditing(false);
    if (selecting && picked.current) selectBox.current?.focus();
    picked.current = false;
  }, [selecting]);

  function rename(name) {
    if (scan.example) renameExample(scan.id, name); // an empty name brings the original back
    else if (single) renameScan(scan.id, name); // an empty name: its default, "Live scan · 8 Dec, 14:32", …
    else renamePair(scan.id, name); // an empty name changes nothing
    setEditing(false);
    onRenamed();
  }

  return (
    <div
      ref={card}
      className={`scan-card scan-card-${view} scan-card-${level} ${selecting && selected ? "selected" : ""}`}
      data-leaving={leaving ? "" : undefined}
      data-card-id={!selecting && !editing && !leaving ? scan.id : undefined}
      data-flip-id={leaving ? undefined : scan.id}
      data-fresh={fresh ? "" : undefined}
      data-arriving={arriving ? "" : undefined}
      inert={leaving}
      aria-hidden={leaving || undefined}
    >
      <div className={`scan-card-top ${editing ? "renaming" : ""}`}>
        {/* h3: under the list's "In progress" and "Finished" (h2) */}
        {editing ? (
          // No link while renaming: a click in the field or next to it does not open the scan.
          <NameField name={scan.name} onDone={rename} onCancel={() => setEditing(false)} />
        ) : (
          // The same row whether or not scans are being chosen, so nothing jumps when one is ticked:
          // the one checkbox in the corner, the name, the pencil. Choosing, the name is the
          // checkbox's label instead of a link, stretched over the card the same way (App.css), so a
          // click anywhere ticks the card and does not open the scan. draggable={false}: the
          // browser's own dragging of a link would get in the way of dragging the card onto another.
          <div className="scan-card-title">
            {onSelect && (
              // A real checkbox: Space ticks it, and a screen reader says "Select “Lab”, checkbox, ticked".
              // Not choosing yet, ticking it starts the choosing with this card.
              <input
                ref={selectBox}
                id={boxId}
                type="checkbox"
                className="scan-card-pick"
                checked={selecting && selected}
                onChange={() => {
                  if (!selecting) picked.current = true;
                  onSelect(scan.id);
                }}
                aria-label={t("scans.card.select", { name: scan.name })}
                title={selecting ? undefined : t("scans.card.selectTitle")}
                aria-keyshortcuts={selecting ? "Alt+ArrowUp Alt+ArrowDown" : undefined}
              />
            )}
            <h3 className="scan-card-name">
              {selecting ? (
                <label htmlFor={boxId} className="scan-card-select">
                  {scan.name}
                </label>
              ) : (
                <Link to={`/scans/${scan.id}`} className="scan-card-link" draggable={false} aria-keyshortcuts={onSelect ? "Alt+ArrowUp Alt+ArrowDown" : undefined}>
                  {scan.name}
                </Link>
              )}
            </h3>
            {renamable && (
              <button ref={renameButton} type="button" className="icon-button scan-card-rename-trigger" onClick={() => setEditing(true)} aria-label={t("scans.card.rename", { name: scan.name })} title={t("common.rename")}>
                <PencilIcon />
              </button>
            )}
          </div>
        )}
        {!list && <WarningBadge scan={scan} />}
      </div>

      <p className="scan-card-meta">
        {scan.demoKey && <span className="scan-card-tag" title={t("scans.card.demoTitle")}>{t("scans.card.demoTag")}</span>}
        {scan.example && t("scans.card.example")}
        {formatDate(scan.createdAt, locale)}
        {scan.sizeMb > 0 && ` · ${formatSize(scan.sizeMb)}` /* compared AR/Live scans have no upload size */}
        {full && before?.durationS != null && after?.durationS != null && ` · ${t("scans.card.videoPair", { before: formatDuration(before.durationS), after: formatDuration(after.durationS) })}`}
        {full && scan.durationS != null && ` · ${t("scans.card.video", { duration: formatDuration(scan.durationS) })}` /* an uploaded single scan */}
      </p>

      {scan.changes && (
        <p className="scan-card-changes">
          {t("scans.card.changes", { moved: scan.changes.moved, missing: scan.changes.missing, new: scan.changes.new })}
        </p>
      )}
      {full && scan.status === "ready" && before?.points > 0 && after?.points > 0 && (
        <p className="scan-card-meta">
          {t("scans.card.models", { points: (before.points + after.points).toLocaleString(locale), frames: before.registered + after.registered })}
        </p>
      )}
      {/* One scan (Upload, Live or AR), not compared: its model, or a pointer to watch it grow. */}
      {full && scan.kind === "single" && scan.status === "ready" && scan.model?.points > 0 && (
        <p className="scan-card-meta">
          {scan.mode && `${scan.mode} · `}
          {t("scans.card.model", { points: scan.model.points.toLocaleString(locale), frames: scan.model.registered })}
        </p>
      )}
      {full && scan.kind === "single" && scan.status === "processing" && <p className="scan-card-meta">{t("scans.card.watch")}</p>}
      {/* The error comes before the bar, so that the bar and the buttons end every card (App.css). */}
      {full && scan.error && (
        <p className="scan-card-error">
          {scan.error.recording ? t(scan.error.recording === "before" ? "scans.beforeRecording" : "scans.afterRecording", { text: scan.error.message }) : scan.error.message}
        </p>
      )}
      <ScanProgress scan={scan} badge={list ? <WarningBadge scan={scan} /> : undefined} />
      {deletable && (
        <div className="scan-card-actions">
          <DeleteScan scan={scan} icon />
        </div>
      )}
    </div>
  );
}
