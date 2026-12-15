import { useState } from "react";
import { useLocale, useT, changeName } from "../../i18n";
import { ChangeShapeIcon } from "../Icons";
import { CHANGE_COLORS, CHANGE_SHAPES } from "./changeColors";
import ChangeGroups from "./ChangeGroups";
import RenamableRow from "./RenamableRow";
import SortSelect, { sortRows } from "./SortSelect";

const KIND_TEXT = { moved: "change.moved", missing: "change.missing", new: "change.new" }; // keys of i18n/en.js
const KIND_ORDER = Object.keys(KIND_TEXT); // "Sort by kind": moved first
// The groups of "Sort by kind" (ChangeGroups.jsx): a heading per kind, with its colour and shape.
const KINDS = KIND_ORDER.map((key) => ({ key, labelKey: KIND_TEXT[key], color: CHANGE_COLORS[key], shape: CHANGE_SHAPES[key] }));

function distance(a, b) {
  return Math.hypot(a[0] - b[0], a[2] - b[2]);
}

// Side list of all changes. Clicking one highlights it in 3D (and the other way round).
// `metric`: positions are in metres, so distances can be shown (reconstructions, the examples
// included, have no absolute scale, so the viewer passes false).
// `onRename(index, name)`: the selected change gets a Rename button (RenamableRow.jsx).
// The list can be sorted (SortSelect.jsx); `i` stays each change's place in `changes`.
// The server names a change by its size ("Small item", ...) or the twin's class (`label`), and
// marks one made mostly of points the scan guessed (`uncertain`): a faded shape and "uncertain".
// Each row starts with its kind's shape in its colour, as its 3D marker (changeColors.js). Sorted
// by kind, it is shown in groups, one per kind (ChangeGroups.jsx).
export default function ChangeList({ changes, selected, onSelect, onRename, metric = true }) {
  const [sort, setSort] = useState("kind");
  const t = useT();
  const locale = useLocale();
  if (changes.length === 0) {
    return <p className="muted">{t("viewer.noChanges")}</p>;
  }

  const object = t("viewer.object");
  const rows = sortRows(changes, sort, { kindOf: (c) => c.kind, order: KIND_ORDER, nameOf: (c) => changeName(c.label) ?? object });
  return (
    <>
      {changes.length > 1 && <SortSelect value={sort} onChange={setSort} />}
      <ChangeGroups
        rows={rows}
        grouped={sort === "kind"}
        kinds={KINDS.map((kind) => ({ ...kind, label: t(kind.labelKey) }))}
        kindOf={(c) => c.kind}
        renderRow={({ item: change, index: i }) => (
          <RenamableRow
            selected={i === selected}
            onSelect={() => onSelect(i === selected ? null : i)}
            name={changeName(change.label) ?? object}
            onRename={onRename && ((name) => onRename(i, name))}
          >
            <ChangeShapeIcon shape={CHANGE_SHAPES[change.kind]} color={CHANGE_COLORS[change.kind]} faded={change.uncertain} />
            <span className={`change-text ${change.uncertain ? "uncertain" : ""}`}>
              <strong>{changeName(change.label) ?? object}</strong> — {t(KIND_TEXT[change.kind])}
              {change.uncertain && <span className="muted"> · {t("viewer.uncertain")}</span>}
              {metric && change.kind === "moved" && change.previous_position && (
                <span className="muted"> {t("viewer.movedBy", { distance: `${distance(change.position, change.previous_position).toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} m` })}</span>
              )}
            </span>
          </RenamableRow>
        )}
      />
    </>
  );
}
