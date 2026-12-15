import { useEffect, useId, useRef, useState } from "react";
import { pairsWith } from "../api/library";
import { trash } from "../api/trash";
import { TrashIcon } from "./Icons";
import { translate, useT } from "../i18n";

// "Delete" for one of your scans, or "Remove" for a comparison, with a second step to confirm
// in place (no browser dialog). Confirming hides it at once and shows "Deleted … Undo" at the
// bottom of the screen; the real delete happens a few seconds later, unless Undo is pressed
// (api/trash.js). A scan is deleted on the server and here, with the comparisons that use it; a
// comparison is only taken off My scans, since the server cannot delete one; so is a built-in
// example (scan.example), which can be brought back there (api/examples.js). Used on the My scans
// cards and in the viewer.
//
// `scan` is a card or the viewer's scan: { id, name, kind } (kind "single" for one scan).
// onDeleted() right after confirming (the viewer goes back to My scans).
// `wordy`: where it stands on its own (the viewer), the button says what it does in full ("Delete
// this scan"), and those words are its name too (what you see is what a voice command says); on a
// card it is a trash can icon (`icon`), with what it does in its tooltip and label, or else a
// smaller button that says "Delete".
export default function DeleteScan({ scan, onDeleted, className = "", wordy = false, icon = false }) {
  const t = useT();
  const single = scan.kind === "single";
  const [asking, setAsking] = useState(false);
  const [pairs, setPairs] = useState([]); // asked when confirming: what goes with the scan
  const questionId = useId();
  const trigger = useRef(null);
  const cancel = useRef(null);
  const returnFocus = useRef(false);

  useEffect(() => {
    if (asking) cancel.current?.focus();
    else if (returnFocus.current) trigger.current?.focus();
    returnFocus.current = false;
  }, [asking]);

  function ask() {
    setPairs(single ? pairsWith(scan.id).map((p) => p.name) : []);
    setAsking(true);
  }

  function back() {
    returnFocus.current = true;
    setAsking(false);
  }

  function confirm() {
    trash(scan);
    onDeleted?.();
  }

  const verb = single ? t("common.delete") : t("scans.delete.remove");
  const label = t(single ? "scans.delete.labelDelete" : "scans.delete.labelRemove", { name: scan.name });
  return (
    <div className={`delete-scan ${className}`}>
      {!asking ? (
        icon ? (
          <button ref={trigger} type="button" className="icon-button delete-scan-trigger" onClick={ask} aria-label={label} title={single ? t("common.delete") : t("scans.delete.removeFromList")}>
            <TrashIcon />
          </button>
        ) : (
          <button ref={trigger} type="button" className={`button secondary ${wordy ? "" : "small"} delete-scan-trigger`} onClick={ask} aria-label={wordy ? undefined : label}>
            {wordy ? (single ? t("scans.delete.thisScan") : t("scans.delete.removeFromList")) : verb}
          </button>
        )
      ) : (
        <div className="delete-scan-confirm" role="group" aria-labelledby={questionId} onKeyDown={(e) => e.key === "Escape" && back()}>
          <p id={questionId}>
            {`${t(single ? "scans.delete.ask" : "scans.delete.askRemove", { name: scan.name })} `}
            <span className="muted">{scan.example ? t("scans.delete.example") : single ? goesToo(pairs) : t("scans.delete.keepsScans")}</span>
          </p>
          <div className="delete-scan-buttons">
            <button type="button" className="button" onClick={confirm}>
              {verb}
            </button>
            <button ref={cancel} type="button" className="button secondary" onClick={back}>
              {t("common.cancel")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function goesToo(pairs) {
  if (pairs.length === 0) return translate("scans.undoHint");
  if (pairs.length === 1) return translate("scans.delete.goesOne", { name: pairs[0] });
  return translate("scans.delete.goesMany", { count: pairs.length });
}
