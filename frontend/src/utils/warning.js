import { translate } from "../i18n";

// A warning with its label in the language chosen when the label is read (a getter, so a stored
// warning follows the EN / DE switch).
const warning = (level) => ({
  level,
  get label() {
    return translate(`warning.${level}`);
  },
});

// Turns a scan into a warning level: how much changed in the room.
// The thresholds are a first guess — tune them once we see real results.
export function getWarning(scan) {
  if (scan.status === "processing") return warning("processing");
  if (scan.status === "failed") return warning("failed");
  if (scan.status === "incomplete") return warning("incomplete");
  if (scan.kind === "single") return warning("model"); // one scan: nothing compared, no changes

  const { moved, missing, new: added } = scan.changes;
  const total = moved + missing + added;

  if (total === 0) return warning("none");
  if (total <= 3) return warning("low");
  if (total <= 9) return warning("medium");
  return warning("high");
}
