import { useLanguage } from "../i18n";
import { getWarning } from "../utils/warning";

// Small coloured pill: green = untouched ... red = many changes.
// The colour comes from the CSS class, e.g. "badge badge-high".
export default function WarningBadge({ scan }) {
  useLanguage(); // draw again when EN / DE changes: the label is read in the chosen language
  const { level, label } = getWarning(scan);
  return <span className={`badge badge-${level}`}>{label}</span>;
}
