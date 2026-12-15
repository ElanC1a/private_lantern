import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useT } from "../i18n";
import { inertOutside, lockScroll, trapTab } from "../utils/focus";
import { afterExit } from "../utils/motion";
import { readSetting, writeSetting } from "../utils/storage";
import "./HelpButton.css";

// A round "?" button that opens a short tutorial in a modal dialog: a card in the middle of the
// screen, the page behind it dimmed and blurred and out of reach until it closes. Esc, the close
// button or a click on the backdrop close it. Focus goes to the dialog's heading when it opens and
// back to the button when it closes; Tab stays inside; the page behind does not scroll.
//
//   label     the button's name for screen readers and its tooltip ("How AR scanning works")
//   title     the dialog's heading
//   tone      the button's look: "page" (follows the light/dark theme) or "dark" (dark glass over
//             the camera image, as the viewer's buttons). The dialog always follows the theme.
//   contained render the dialog where the button is, not in the browser's top layer: for the AR
//             view, where only the WebXR dom-overlay element is shown over the camera
//   seenKey   remembered once opened (localStorage): until then a small dot on the button says
//             there is something to read. Several buttons with the same key share it.
//
// Two ways to be modal:
//   - the native <dialog> with showModal() (top layer, the page inert, Esc), where it exists;
//   - else, and when `contained`: a fixed layer with role="dialog" aria-modal="true", everything
//     outside it made inert and aria-hidden, and Tab kept inside by hand (utils/focus.js).
// Either way the <dialog>/<div> covers the whole screen and is itself the backdrop; the card sits
// in its middle. Animated by motion.css: opening plays as the dialog is shown; closing marks it
// data-leaving and hides it when that animation ends (at once where none runs). Focus, scroll and
// inert never wait for it: the page is usable again as the closing starts.

const STORAGE_PREFIX = "roomreset.help.";
const nativeDialog = typeof HTMLDialogElement === "function" && typeof HTMLDialogElement.prototype.showModal === "function";

export default function HelpButton({ label, title, tone = "page", contained = false, seenKey, className = "", children }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState(() => !seenKey || readSetting(STORAGE_PREFIX + seenKey) === "seen");
  const native = nativeDialog && !contained;
  const button = useRef(null);
  const layer = useRef(null); // the <dialog> or fallback <div>: full screen, the backdrop
  const card = useRef(null);
  const heading = useRef(null);
  const shown = useRef(false);
  const undo = useRef([]); // what opening changed outside the dialog (scroll lock, inert), undone on close
  const endClosing = useRef(null); // ends a closing animation at once (and hides the dialog)
  const pressedOnBackdrop = useRef(false);
  const id = useId();
  const dialogId = `help-dialog${id}`;
  const headingId = `help-title${id}`;

  function show() {
    if (shown.current) return;
    endClosing.current?.(); // still fading out from the last time: gone now
    const el = layer.current;
    shown.current = true;
    if (native) {
      el.inert = false;
      el.showModal();
    } else {
      el.hidden = false;
      undo.current.push(inertOutside(el));
    }
    undo.current.push(lockScroll());
    heading.current?.focus();
    setOpen(true);
    if (!seen) {
      setSeen(true);
      writeSetting(STORAGE_PREFIX + seenKey, "seen");
    }
  }

  function hide() {
    if (!shown.current) return;
    shown.current = false;
    const el = layer.current;
    while (undo.current.length) undo.current.pop()();
    if (native && el.open) {
      // Leave the top layer now (the page is usable and the button can take the focus), but stay
      // on screen, out of reach, while the closing plays.
      el.inert = true;
      el.close();
      el.show();
    }
    button.current?.focus({ preventScroll: true });
    setOpen(false);
    let stop = null;
    const gone = () => {
      stop?.();
      endClosing.current = null;
      delete el.dataset.leaving;
      if (native) {
        if (el.open) el.close();
        el.inert = false;
      } else {
        el.hidden = true;
        el.inert = false;
      }
    };
    if (!native) el.inert = true; // out of reach while it fades (the native one is made inert above)
    el.dataset.leaving = ""; // motion.css: the closing animation
    endClosing.current = gone;
    stop = afterExit(el, gone);
  }

  // Gone from the page while open (the scan moved on): undo the scroll lock and inert.
  useEffect(
    () => () => {
      while (undo.current.length) undo.current.pop()();
    },
    []
  );

  function onKeyDown(event) {
    // Not for the views around it: the Live scan's own Tab trap must not pull the focus out.
    event.stopPropagation();
    if (event.key === "Escape" && !native) {
      event.preventDefault();
      hide();
    }
    trapTab(event, card.current);
  }

  const dialogProps = {
    ref: layer,
    id: dialogId,
    className: `help-layer ${contained ? "help-contained" : ""}`,
    "aria-labelledby": headingId,
    onKeyDown,
    // A press that starts and ends on the backdrop (not a text selection dragged out of the card).
    onPointerDown: (event) => (pressedOnBackdrop.current = event.target === event.currentTarget),
    onClick: (event) => {
      if (event.target === event.currentTarget && pressedOnBackdrop.current) hide();
    },
  };

  const content = (
    <div ref={card} className="help-card">
      <div className="help-head">
        <h2 ref={heading} id={headingId} className="help-title" tabIndex={-1}>
          {title}
        </h2>
        <button type="button" className="help-close" aria-label={t("common.close")} onClick={hide}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </div>
      {/* Its own scroll; focusable, so the arrow keys scroll it too. Inside it the text itself
          (help-flow): two columns where the card is wide enough (HelpButton.css). */}
      <div className="help-body" tabIndex={0} role="region" aria-labelledby={headingId}>
        <div className="help-flow">{children}</div>
      </div>
    </div>
  );

  const dialog = native ? (
    <dialog
      {...dialogProps}
      onCancel={(event) => {
        event.preventDefault(); // Esc: close with the animation
        hide();
      }}
      onClose={() => shown.current && !layer.current?.open && hide()} // closed by the browser itself (not a stale event of an earlier closing)
    >
      {content}
    </dialog>
  ) : (
    <div {...dialogProps} role="dialog" aria-modal="true" hidden>
      {content}
    </div>
  );

  return (
    <div className={`help help-${tone} ${open ? "open" : ""} ${className}`}>
      <button
        ref={button}
        type="button"
        className="help-button"
        aria-label={label}
        title={label}
        aria-expanded={open}
        aria-controls={dialogId}
        aria-haspopup="dialog"
        onClick={show}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9.2" />
          <path d="M9.4 9.3a2.7 2.7 0 0 1 5.2 1c0 1.8-2.6 2.3-2.6 3.9" />
          <circle cx="12" cy="17.2" r="0.6" fill="currentColor" />
        </svg>
        {!seen && <span className="help-new" aria-hidden="true" />}
      </button>
      {/* In the top layer or at the end of the page, so nothing on the page can cover it; in place
          when `contained`, with a z-index above the camera view's controls (HelpButton.css). */}
      {contained ? dialog : createPortal(dialog, document.body)}
    </div>
  );
}
