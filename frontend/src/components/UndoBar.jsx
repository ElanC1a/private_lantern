import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { dismiss, getEntries, hold, subscribe, undo, UNDO_MS } from "../api/trash";
import { useExit, useLeaving } from "../utils/motion";
import { useT } from "../i18n";

// The bar at the bottom of the screen after a delete: "Deleted “Lab”. Undo", with a line that runs
// out when the delete really happens (api/trash.js). On every page (Layout.jsx), so it stays when
// the scan's own page goes back to My scans after "Delete this scan".
export default function UndoBar() {
  const t = useT();
  // Re-render whenever api/trash.js changes (useSyncExternalStore: React's way to follow a store
  // that lives outside React).
  const entries = useSyncExternalStore(subscribe, getEntries);
  const newest = entries.findLast((e) => e.state === "waiting");
  // A bar that is done goes back down (motion.css), out of reach at once (useLeaving).
  const [shown, gone] = useLeaving(entries, (entry) => entry.key);

  // The deleted card had the keyboard focus, and it is gone: move it to "Undo", so Enter brings
  // the scan back and Tab goes on from there. One frame later, after a page change (Layout.jsx)
  // has moved the focus to the new page.
  const undoButton = useRef(null);
  const focused = useRef(null);
  useEffect(() => {
    if (!newest || focused.current === newest.key) return;
    focused.current = newest.key;
    const frame = requestAnimationFrame(() => undoButton.current?.focus({ preventScroll: true }));
    return () => cancelAnimationFrame(frame);
  }, [newest]);

  // A bar that had the focus goes away (the time ran out, or Close): the browser would drop the
  // focus to the page's start. Put it on the page's content instead, where Tab goes on from.
  // At once when the bar starts leaving (it is inert then), not after its animation.
  const holdsFocus = useRef(false);
  useLayoutEffect(() => {
    if (document.activeElement?.closest?.(".undo-bar[data-leaving]")) {
      holdsFocus.current = false;
      document.getElementById("main")?.focus({ preventScroll: true });
    }
  }, [entries]);
  useEffect(() => {
    if (!holdsFocus.current) return;
    const frame = requestAnimationFrame(() => {
      if (document.activeElement && document.activeElement !== document.body) return;
      holdsFocus.current = false;
      document.getElementById("main")?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [entries]);

  // Undo: the scan's card is back; the focus goes to it (its name), as it was before the delete.
  // After several were deleted together (entry.items), to the first of them that is on the page.
  function restore(entry) {
    undo(entry);
    requestAnimationFrame(() => {
      const links = entry.items.map(({ scan }) => document.querySelector(`.scan-card-link[href="/scans/${CSS.escape(scan.id)}"]`));
      const card = links.find(Boolean);
      if (card) card.focus();
      else document.getElementById("main")?.focus({ preventScroll: true });
    });
  }

  return (
    // aria-live: a screen reader reads out each message that appears here
    <div
      className="undo-stack"
      aria-live="polite"
      onFocus={() => (holdsFocus.current = true)}
      onBlur={(event) => (holdsFocus.current = event.currentTarget.contains(event.relatedTarget))}
    >
      {shown.map(({ item: entry, key, leaving }) => (
        <Bar key={key} entry={entry} leaving={leaving} onGone={() => gone(key)}>
          <p role={entry.state === "failed" ? "alert" : undefined}>{entry.text}</p>
          {entry.state === "waiting" && (
            <button type="button" className="undo-button" onClick={() => restore(entry)} ref={entry === newest ? undoButton : undefined}>
              {t("common.undo")}
            </button>
          )}
          {entry.state === "deleting" && <span className="undo-note">{t("scans.undo.deleting")}</span>}
          {entry.state === "failed" && (
            <button type="button" className="undo-close" onClick={() => dismiss(entry)} aria-label={t("scans.undo.close")}>
              ×
            </button>
          )}
          {/* Runs out in UNDO_MS: when it is gone, the scan is deleted for good. */}
          {entry.state === "waiting" && <span className="undo-timer" style={{ animationDuration: `${UNDO_MS}ms` }} aria-hidden="true" />}
        </Bar>
      ))}
    </div>
  );
}

// One bar; `leaving`: it is done and goes back down, then `onGone`.
// While it is held (the mouse over it, or the keyboard focus in it), its wait stands still: the
// delete (api/trash.js hold) and the line that shows it (data-held, App.css). Focus counts when it
// shows (:focus-visible): a keyboard or screen reader user is on the bar. "Undo" also takes the
// focus after a delete by mouse, without a ring: that must not stop the clock.
function Bar({ entry, leaving, onGone, children }) {
  const bar = useRef(null);
  useExit(bar, leaving, onGone);
  const [pointer, setPointer] = useState(false);
  const [focus, setFocus] = useState(false);
  const held = entry.state === "waiting" && !leaving && (pointer || focus);
  useEffect(() => {
    hold(entry, held);
  }, [entry.key, held]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div
      ref={bar}
      className={`undo-bar undo-bar-${entry.state}`}
      data-leaving={leaving ? "" : undefined}
      data-held={held ? "" : undefined}
      inert={leaving}
      aria-hidden={leaving || undefined}
      onPointerEnter={(event) => event.pointerType !== "touch" && setPointer(true)}
      onPointerLeave={() => setPointer(false)}
      onFocus={(event) => setFocus(focusShows(event.target))}
      onBlur={(event) => !event.currentTarget.contains(event.relatedTarget) && setFocus(false)}
      onKeyUp={(event) => setFocus(focusShows(event.target))}
    >
      {children}
    </div>
  );
}

// Whether the browser shows the focus ring on `el` (it does after a key, not after a click).
function focusShows(el) {
  try {
    return el.matches(":focus-visible");
  } catch {
    return true; // a browser without :focus-visible: any focus holds the bar
  }
}
