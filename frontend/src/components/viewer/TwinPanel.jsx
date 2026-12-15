import { useState } from "react";
import { TWIN_ORDER, TWIN_STATUS, length } from "../../api/twin";
import ChangeGroups from "./ChangeGroups";
import RenamableRow from "./RenamableRow";
import SortSelect, { sortRows } from "./SortSelect";
import { arrowKeys } from "../../utils/keys";
import { SERVER_LANGUAGE, useT } from "../../i18n";
import { capitalise } from "./TwinLayer";

// The sidebar of the Objects view: how well the scans line up, a filter per kind of change, the
// objects, and what the selected one is based on. `onRename(index, name)`: the selected object
// gets a Rename button (RenamableRow.jsx). Sorted by kind, the objects are shown in groups, one
// per colour (ChangeGroups.jsx).
export default function TwinPanel({ twin, error, state, onState, visible, onVisible, selected, onSelect, onRename }) {
  const [sort, setSort] = useState("kind"); // SortSelect.jsx
  const t = useT();
  if (error) return <p className="error" role="alert" lang={error.lang}>{error.message} {error.hint && <span className="muted">{error.hint}</span>}</p>;
  if (!twin || twin.status === "processing") {
    return <p className="muted" role="status">{t("viewer.twin.processing")}</p>;
  }
  if (twin.status === "failed") {
    return <p className="error" role="alert" lang={SERVER_LANGUAGE}>{twin.error?.message} <span className="muted">{twin.error?.hint}</span></p>;
  }
  const registration = twin.registration;
  const counts = Object.fromEntries(TWIN_ORDER.map((s) => [s, twin.changes.filter((c) => c.status === s).length]));
  const chosen = selected != null ? twin.changes[selected] : null;
  // Only the kinds whose filter is switched on. Filtered after sorting: each row keeps its `index`.
  const rows = sortRows(twin.changes, sort, { kindOf: (c) => c.status, order: TWIN_ORDER, nameOf: (c) => c.label ?? "" }).filter((row) => visible.has(row.item.status));

  return (
    <div className="twin-panel">
      {registration.status !== "ok" && (
        <p className="error" role="alert">
          {registration.status === "failed"
            ? t("viewer.twin.alignFailed")
            : t("viewer.twin.alignRough")}
        </p>
      )}
      <div className="mode-switch twin-state" role="radiogroup" aria-label={t("viewer.twin.whichTime")} onKeyDown={arrowKeys}>
        {["before", "after"].map((s) => (
          <button key={s} type="button" role="radio" aria-checked={state === s} tabIndex={state === s ? 0 : -1} className={state === s ? "active" : ""} onClick={() => onState(s)}>
            {t(s === "before" ? "viewer.mode.before" : "viewer.mode.after")}
          </button>
        ))}
      </div>
      <div className="twin-filters">
        {TWIN_ORDER.filter((s) => counts[s] > 0).map((s) => (
          <label key={s} className="twin-filter" style={{ borderColor: TWIN_STATUS[s].color }}>
            <input type="checkbox" checked={visible.has(s)} onChange={() => onVisible(toggle(visible, s))} />
            {TWIN_STATUS[s].label} {counts[s]}
          </label>
        ))}
      </div>
      {twin.changes.length > 1 && <SortSelect value={sort} onChange={setSort} />}
      <ChangeGroups
        rows={rows}
        grouped={sort === "kind"}
        kinds={TWIN_ORDER.map((key) => ({ key, ...TWIN_STATUS[key] }))}
        kindOf={(c) => c.status}
        renderRow={({ item: change, index: i }) => (
              <RenamableRow selected={i === selected} onSelect={() => onSelect(i === selected ? null : i)} name={capitalise(change.label)} onRename={onRename && ((name) => onRename(i, name))}>
                <span className="change-dot" style={{ background: TWIN_STATUS[change.status].color }} />
                <span className="change-text">
                  <strong>{capitalise(change.label)}</strong> — {TWIN_STATUS[change.status].label}
                  {change.status === "moved" && length(change, twin.units) && <span className="muted"> {t("viewer.movedBy", { distance: length(change, twin.units) })}</span>}
                  {change.status === "rotated" && <span className="muted"> {t("viewer.movedBy", { distance: `${Math.round(Math.abs(change.rotation_degrees))}°` })}</span>}
                </span>
              </RenamableRow>
        )}
      />
      {chosen && <Details change={chosen} units={twin.units} />}
      <p className="muted twin-footnote">
        {t("viewer.twin.linedUp", { distance: length({ distance: registration.inlier_rmse }, twin.units) ?? "—", percent: Math.round(registration.fitness * 100) })}
        {twin.units?.kind === "estimated-metres" && t("viewer.twin.estimates")}
      </p>
    </div>
  );
}

function Details({ change, units }) {
  const t = useT();
  const e = change.evidence ?? {};
  const rows = [
    [t("viewer.twin.confidence"), `${Math.round(change.confidence * 100)}%`],
    change.distance != null && [t("viewer.twin.status.moved"), length(change, units) ?? change.distance.toFixed(2)],
    change.rotation_degrees != null && [t("viewer.twin.status.rotated"), `${Math.round(change.rotation_degrees)}°`],
    change.size && [t("viewer.twin.size"), change.size.map((v) => length({ distance: v }, units) ?? v.toFixed(2)).join(" × ")],
    e.persistence != null && [t("viewer.twin.persistence"), `${Math.round(e.persistence * 100)}%`],
    e.free != null && [t("viewer.twin.free"), `${Math.round(e.free * 100)}%`],
    e.occluded != null && e.occluded > 0 && [t("viewer.twin.occluded"), `${Math.round(e.occluded * 100)}%`],
    e.views != null && [t("viewer.twin.views"), e.views],
    e.redetected && [t("viewer.twin.redetected"), `${e.redetected.frame} (${Math.round(e.redetected.score * 100)}%)`],
    e.reason && [t("viewer.twin.note"), e.reason],
  ].filter(Boolean);
  return (
    <dl className="twin-details">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function toggle(set, value) {
  const next = new Set(set);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}
