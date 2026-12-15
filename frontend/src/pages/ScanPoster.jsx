import { ArIcon, LiveIcon, UploadIcon } from "../components/Icons";
import { NOTES } from "../components/newscan/roomModel";
import { useT } from "../i18n";
import ScanRoom, { RoomPause } from "../components/newscan/ScanRoom";
import "./Scan.css";

// The New scan page's poster (design decision 30), for a computer or tablet: the parts of it the
// phone layout does not have, in a chunk of their own that only a wide screen loads
// (pages/Scan.jsx says which layout is drawn and lays both out):
//   - the room behind the whole page (components/newscan/ScanRoom.jsx; turning in 3D on a
//     computer), showing what the chosen way shows while you scan, with notes on what its dots
//     mean, and its pause button;
//   - the headline's second line (Recommendation) and the top of the chosen way's spec sheet
//     ("the tag", TagHead: number, name, "?", what it gives); its own page goes under it.
// Its styles: Scan.css (loaded with this chunk).
export { RoomPause, ScanRoom };

const ICONS = { upload: UploadIcon, live: LiveIcon, xr: ArIcon };

// The top of the chosen way's tag: its number (of all), its name; for screen readers, what it
// gives in a sentence (on screen: the tags beside the words) and what the notes in the room say.
// (Its "?" is its page's own, set at the head's right end by Scan.css: the same button in both
// layouts, so an open tutorial stays open when the layout changes. Its status is the small print
// over its word; why it cannot start, its page's warning.)
export function TagHead({ modes, mode, position }) {
  const t = useT();
  const Icon = ICONS[mode.key];
  return (
    <>
      <div className="scan-tag-head">
        <span className="scan-tag-no" aria-hidden="true">
          {Icon && <Icon size={16} />}
          {/* keyed: the number rolls over to the new one, as a lap counter (Scan.css) */}
          <span className="scan-tag-count">
            <span key={mode.key} className="scan-tag-digit">
              {String(position + 1).padStart(2, "0")}
            </span>
          </span>
          <span className="scan-tag-of">/{String(modes.length).padStart(2, "0")}</span>
        </span>
        {/* keyed: each way's name comes in anew */}
        <h2 key={mode.key} className="scan-tag-title">
          {t(mode.heading)}
        </h2>
      </div>
      <p className="scan-tag-gives">
        {t(mode.gives)}
      </p>
      <p className="sr-only">{t("newscan.roomBehind", { notes: NOTES[mode.key].map((note) => t(note.long)).join(". ") })}</p>
    </>
  );
}

// The headline's second line: which way suits this device, then why (on a phone only the first
// reason: the others are said where they matter, on the way's own tag).
export function Recommendation({ modes, recommendation }) {
  const t = useT();
  const label = modes.find((m) => m.key === recommendation.key).label;
  const [first, ...more] = recommendation.why.filter(Boolean);
  return (
    <p className="scan-lede" role="status">
      <span className="scan-lede-say">
        {t("newscan.useBefore")} <strong>{label}</strong> {t("newscan.useAfter")}
      </span>{" "}
      <span className="scan-lede-why">
        {first}
        {more.map((why) => (
          <span key={why} className="scan-why-more">
            {" "}
            {why}
          </span>
        ))}
      </span>
    </p>
  );
}
