import { useEffect, useId, useRef, useState } from "react";
import { useT } from "../../i18n";
import { PencilIcon } from "../Icons";

// One row of an object list (ChangeList, TwinPanel): the button that selects the object, and,
// while it is selected, a pencil ("Rename", as on the My scans cards) next to it. It swaps the row for a small form:
// Enter or Save keeps the new name, Escape or Cancel leaves it as it was. With a mouse, a
// double-click on the row opens that form directly (a touch screen has no double-click: there
// the pencil is the way). Under the field, a line says that an empty name brings the original back.
//
//   name      what the object is called now (the form starts with it)
//   onRename  called with the new name; an empty one brings the original name back.
//             Leave it out and the row cannot be renamed.
//   children  what the select button shows (dot and text)
export default function RenamableRow({ selected, onSelect, name, onRename, children }) {
  const [editing, setEditing] = useState(false);
  const t = useT();
  const hintId = useId();
  // Save, Cancel or Escape takes the form away: the keyboard focus goes back to the row's pencil.
  const renameButton = useRef(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (wasEditing.current && !editing) renameButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  if (editing) {
    return (
      <form
        className="change-edit-box"
        onSubmit={(event) => {
          event.preventDefault(); // a form would reload the page by default
          onRename(new FormData(event.target).get("name"));
          setEditing(false);
        }}
        onKeyDown={(event) => event.key === "Escape" && setEditing(false)}
      >
        <div className="change-edit">
          <input name="name" defaultValue={name} aria-label={t("viewer.rename.field")} aria-describedby={hintId} maxLength={40} autoFocus autoComplete="off" enterKeyHint="done" onFocus={(event) => event.target.select()} />
          <button type="submit" className="change-rename">{t("viewer.rename.save")}</button>
          <button type="button" className="change-rename" onClick={() => setEditing(false)}>{t("common.cancel")}</button>
        </div>
        <p id={hintId} className="rename-hint-text muted">
          {t("viewer.originalNameHint")}
        </p>
      </form>
    );
  }

  return (
    <div className="change-row">
      <button
        type="button"
        className={`change-item ${selected ? "selected" : ""}`}
        onClick={onSelect}
        // A double-click is two clicks first: each one switched the selection, so the row is back
        // where it started. Select it if it is not, so it is the selected one when the form closes.
        onDoubleClick={onRename && (() => {
          if (!selected) onSelect();
          setEditing(true);
        })}
        aria-pressed={selected}
      >
        {children}
      </button>
      {selected && onRename && (
        <button ref={renameButton} type="button" className="icon-button change-rename-trigger" onClick={() => setEditing(true)} aria-label={t("viewer.rename.label", { name })} title={t("common.rename")}>
          <PencilIcon />
        </button>
      )}
    </div>
  );
}
