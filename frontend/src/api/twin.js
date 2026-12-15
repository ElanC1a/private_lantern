// The room's digital twin, object by object (backend/api/twin.py, backend/twin/).
//
// A twin comparison of two scans says, per object, whether it moved, turned, appeared, went away,
// or could not be judged (hidden, not looked at, uncertain), with the evidence. This browser keeps
// which twin comparison belongs to which pair of scans (localStorage), so reopening a pair does
// not compare again.
import { get, post } from "./http";
import { locale, translate } from "../i18n";

const KEY = "lantern.twin";

function remembered() {
  try {
    return JSON.parse(localStorage.getItem(KEY)) ?? {};
  } catch {
    return {};
  }
}

function remember(before, after, id) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...remembered(), [`${before}:${after}`]: id }));
  } catch {
    // storage blocked: the comparison is made again next time
  }
}

// The twin comparison of `before` and `after`: the stored one, or a new one. Resolves to the
// Comparison (backend twin/schema.py), possibly still "processing": poll with getTwin(id).
export async function startTwin(before, after) {
  const id = remembered()[`${before}:${after}`];
  if (id) {
    try {
      const comparison = await get(`/api/twin/comparisons/${id}`);
      if (comparison.status !== "failed") return comparison;
    } catch {
      // gone (e.g. another server): make a new one
    }
  }
  const comparison = await post("/api/twin/comparisons", { before, after });
  remember(before, after, comparison.id);
  return comparison;
}

// Forgets the twin comparisons remembered for these pairs of scans ([before, after]), or for any
// pair with `scanId` in it. Returns their ids (their object names are kept under them, names.js).
export function forgetTwins({ pairs = [], scanId = null }) {
  const all = remembered();
  const keys = Object.keys(all).filter((key) => key.split(":").includes(scanId) || pairs.some(([before, after]) => key === `${before}:${after}`));
  if (keys.length === 0) return [];
  const ids = keys.map((key) => all[key]);
  keys.forEach((key) => delete all[key]);
  try {
    localStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    // storage blocked: nothing was kept either
  }
  return ids;
}

export const getTwin = (id) => get(`/api/twin/comparisons/${id}`);

// The status words of the backend (ChangeStatus), how the viewer names and colours them.
// `label` is read when it is shown, in the language chosen then (i18n/areas/viewer.js).
const status = (key, color) => ({
  get label() {
    return translate(`viewer.twin.status.${key}`);
  },
  color,
});
export const TWIN_STATUS = {
  moved: status("moved", "#e67e22"),
  rotated: status("rotated", "#a569bd"),
  added: status("added", "#2e9e5b"),
  removed: status("removed", "#d93025"),
  modified: status("modified", "#f1c40f"),
  possibly_occluded: status("possibly_occluded", "#7b8794"),
  not_observed: status("not_observed", "#5f6b7a"),
  uncertain: status("uncertain", "#a0a7b1"),
  unchanged: status("unchanged", "#4a90d9"),
};

export const TWIN_ORDER = Object.keys(TWIN_STATUS);

// A length in the comparison's units, for people: metres when the scans have them (AR scans) or
// an estimate (classic scans, from the phone's height), else nothing.
export function length(change, units, value = change.distance) {
  if (value == null || !units || units.kind === "model") return null;
  const metres = value * units.to_metres;
  const text = metres < 1 ? `${Math.round(metres * 100)} cm` : `${metres.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 })} m`;
  return units.kind === "estimated-metres" ? `≈ ${text}` : text;
}
