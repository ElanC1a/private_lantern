import { useEffect, useId, useRef, useState } from "react";
import { PencilIcon } from "./Icons";
import { useT } from "../i18n";
// A scan's name with a pencil ("Rename", as on the My scans cards): the name becomes a field; Enter or "Done" keeps it, Escape
// leaves it as it was. `hint`: written under the field (and read with it), e.g. what an empty name
// does.
export default function ScanTitle({ name, onRename, hint }) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const hintId = useId();
  const [draft, setDraft] = useState(name);
  // Done or Escape takes the field away: the keyboard focus goes back to the pencil.
  const renameButton = useRef(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (wasEditing.current && !editing) renameButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  if (!editing) {
    return (
      <div className="rename-form">
        <h1>{name}</h1>
        <button ref={renameButton} type="button" className="icon-button scan-title-rename" onClick={() => (setDraft(name), setEditing(true))} aria-label={t("scans.card.rename", { name })} title={t("common.rename")}>
          <PencilIcon />
        </button>
      </div>
    );
  }
  // While the name is a field, the page keeps its heading for screen readers (the old name).
  return (
    <>
      <h1 className="sr-only">{name}</h1>
      <form
        className="rename-form"
        onSubmit={(event) => {
          event.preventDefault();
          onRename(draft);
          setEditing(false);
        }}
      >
        <label>
          <span className="sr-only">{t("scans.card.name")}</span>
          <input value={draft} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => event.key === "Escape" && setEditing(false)} maxLength={80} autoFocus enterKeyHint="done"
            aria-describedby={hint ? hintId : undefined} />
        </label>
        <button className="button">{t("scans.card.renameDone")}</button>
        {hint && (
          <p id={hintId} className="rename-hint-text muted">
            {hint}
          </p>
        )}
      </form>
    </>
  );
}
