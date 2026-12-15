// How long things in a scan are, in metres.
//
// The 3D view only knows "viewer units" (every room is drawn about 7 units wide, api/viewer.js
// displayTransform). Only an AR scan has a real size: the phone tracked itself in metres, so
// `metres` (how many metres one viewer unit is) is exact. A scan made from photos alone has no
// real size, so it has no scale and the viewer does not offer Measure for it.

import { locale } from "../../i18n";

// A length in viewer units as text: "84 cm", "2.31 m" (the decimal sign of the chosen language).
export function formatLength(units, metres) {
  const length = units * metres;
  return length < 1 ? `${Math.round(length * 100)} cm` : `${length.toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 })} m`;
}

export const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
