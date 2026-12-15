import { useId } from "react";
import { ChangeShapeIcon } from "../Icons";

// The rows of an object list (ChangeList, TwinPanel), either as one flat list or separated by
// kind of change: a small heading per kind (its colour dot, or its shape where the kind has one,
// its name, how many there are), then that kind's rows. The headings are also the legend: they
// say what each colour and shape means.
//
//   rows       from sortRows() (SortSelect.jsx): { item, index }, already in the order to show
//   grouped    true: one group per kind; false: one flat list
//   kinds      the kinds in the order to show them: [{ key, label, color, shape? }] (shape:
//              Icons.jsx ChangeShapeIcon, as the kind's 3D marker)
//   kindOf     (item) => its kind's key
//   renderRow  (row) => what goes inside its <li>
//
// A row keeps its `index` (its place in the original list) whichever group it lands in: the
// selection, the 3D markers and the saved names all go by it.
export default function ChangeGroups({ rows, grouped, kinds, kindOf, renderRow }) {
  const id = useId(); // unique on the page, so each list can be named by its heading
  const list = (some, labelledBy) => (
    <ul className="change-list" aria-labelledby={labelledBy}>
      {some.map((row) => (
        <li key={row.index}>{renderRow(row)}</li>
      ))}
    </ul>
  );
  if (!grouped) return list(rows);

  return (
    <div className="change-groups">
      {kinds.map((kind) => {
        const mine = rows.filter((row) => kindOf(row.item) === kind.key);
        if (mine.length === 0) return null; // no heading for a kind with nothing in it
        return (
          <section key={kind.key} className="change-group">
            {/* h3: the sidebar's title ("Changes", "Objects") is the h2 above. */}
            <h3 id={`${id}-${kind.key}`} className="change-group-title">
              {kind.shape ? <ChangeShapeIcon shape={kind.shape} color={kind.color} /> : <span className="change-dot" style={{ background: kind.color }} />}
              {kind.label} <span className="change-group-count">{mine.length}</span>
            </h3>
            {list(mine, `${id}-${kind.key}`)}
          </section>
        );
      })}
    </div>
  );
}
