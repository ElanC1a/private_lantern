import { useT } from "../../i18n";
import { DOT_CONFIRMED, DOT_SEEN, DOT_SENT, dotCss } from "../scan/dotStyles";

// One note drawn on the New scan page's room (roomModel.js NOTES): a sample dot where it points,
// a leader line up and to its side, a short label, as a callout on a technical drawing. The
// element has no size: it stands at the point it marks, and its parent places it there (the flat
// room by percentages of its drawing, the turning room in its 3D scene, facing the viewer). The
// whole room is decorative (aria-hidden); the page says the same words to screen readers.
// Styles: ScanRoom.css (.room-note).

const STATES = { seen: DOT_SEEN, sent: DOT_SENT, confirmed: DOT_CONFIRMED };

export default function RoomNote({ note, side, narrow = side }) {
  const t = useT();
  const state = STATES[note.kind];
  return (
    <span className="room-note" data-kind={note.kind} data-side={side} data-narrow-side={narrow}>
      <span className="room-note-dot">{state !== undefined ? <i style={dotCss(state, 9)} /> : <i />}</span>
      <svg className="room-note-leader" viewBox="0 0 34 24" width="34" height="24" focusable="false">
        <path d="M1 23L20 4h14" pathLength="1" />
      </svg>
      <span className="room-note-label">{t(note.short)}</span>
    </span>
  );
}
