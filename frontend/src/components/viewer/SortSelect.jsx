// "Sort" above a list of objects (ChangeList, TwinPanel): by kind of change (all the moved ones
// together, then the missing ones, ...), by name, or in the order the server found them.
// Their texts are keys of i18n/areas/viewer.js.
import { useT } from "../../i18n";

export const SORTS = { kind: "viewer.sort.kind", name: "viewer.sort.name", found: "viewer.sort.found" };

// The list's rows in the chosen order, each with its place in the original list (`index`). The
// selection, the 3D markers and the names a person gave all go by that place, so sorting must
// keep it: the rows move, their index does not.
//   kindOf(item)  its kind of change, one of `order` (which says which kind comes first)
//   nameOf(item)  what it is called in the list
export function sortRows(items, sort, { kindOf, order, nameOf }) {
  const rows = items.map((item, index) => ({ item, index }));
  // "|| a.index - b.index": two rows that are equal stay in the order they were found.
  if (sort === "kind") rows.sort((a, b) => order.indexOf(kindOf(a.item)) - order.indexOf(kindOf(b.item)) || a.index - b.index);
  if (sort === "name") rows.sort((a, b) => nameOf(a.item).localeCompare(nameOf(b.item), undefined, { numeric: true }) || a.index - b.index);
  return rows;
}

// The same pill as "Sort" on My scans (App.css .sort-select).
export default function SortSelect({ value, onChange }) {
  const t = useT();
  return (
    <label className="sort-select list-sort">
      <span className="label">{t("viewer.sort")}</span>
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        {Object.entries(SORTS).map(([key, label]) => (
          <option key={key} value={key}>
            {t(label)}
          </option>
        ))}
      </select>
    </label>
  );
}
