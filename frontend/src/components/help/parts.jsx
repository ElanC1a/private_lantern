import { MAP_COLOURS, MAP_DASH, MAP_LINE, MAP_MISSING_LINE } from "../scan/CoverageMap";
import { DOT_CONFIRMED, DOT_SEEN, DOT_SENT, dotCss } from "../scan/dotStyles";
import HintPill from "../scan/HintPill";
import "./help.css";

// Building blocks of the tutorials in the "?" panels (ArHelp, LiveHelp, UploadHelp): a section
// with an uppercase label, a legend row with a small picture of what it explains, and a hint
// drawn like the instruction over the camera. The pictures are drawn from the same values as the
// scanning views (components/scan/: dotStyles.js, CoverageMap.jsx, HintPill.jsx).

export function Section({ label, children }) {
  return (
    <section className="help-section">
      <h3 className="label help-label">{label}</h3>
      {children}
    </section>
  );
}

// A list of legend rows: <Legend><Row swatch={<Swatch …/>}>text</Row></Legend>
export function Legend({ children }) {
  return <ul className="help-legend">{children}</ul>;
}

export function Row({ swatch, children }) {
  return (
    <li>
      <span className="help-swatch-cell">{swatch}</span>
      <span>{children}</span>
    </li>
  );
}

// The picture: a dark tile (the camera image) with a dot or a line on it, drawn with the values
// the scanning views draw with (scan/dotStyles.js, scan/CoverageMap.jsx), so the legend looks like
// what it explains and the same meaning has the same swatch in every tutorial.
// kind: "seen" | "sent" | "confirmed" (dots over the camera),
//       "map-filmed" | "map-missing" | "map-path" | "map-start" (the map's lines and marks).
const DOT_KINDS = { seen: DOT_SEEN, sent: DOT_SENT, confirmed: DOT_CONFIRMED };
// a missing stretch is dashed on the map (CoverageMap.jsx): the same dashes here
const [DASH, GAP] = MAP_DASH;
const dashed = (colour) => `repeating-linear-gradient(to right, ${colour} 0 ${DASH}px, transparent ${DASH}px ${DASH + GAP}px)`;
const MAP_KINDS = {
  "map-filmed": { width: 26, height: MAP_LINE, borderRadius: 2, background: MAP_COLOURS.filmed },
  "map-missing": { width: 26 + GAP, height: MAP_MISSING_LINE, background: dashed(MAP_COLOURS.missing) },
  "map-path": { width: 26, height: 2, borderRadius: 1, background: MAP_COLOURS.path },
  "map-start": { width: 11, height: 11, borderRadius: "50%", border: `1.5px solid ${MAP_COLOURS.marker}` },
};

export function Swatch({ kind }) {
  const style = kind in DOT_KINDS ? dotCss(DOT_KINDS[kind], 12) : MAP_KINDS[kind];
  return (
    <span className="help-swatch" aria-hidden="true">
      <i style={style} />
    </span>
  );
}

// An instruction as it appears over the camera (scan/HintPill.jsx), small. level: "warn" (red),
// "ok" (green) or "info".
export function Hint({ level = "info", children }) {
  return (
    <HintPill level={level} compact>
      {children}
    </HintPill>
  );
}

// Hint rows: the hint, then why or what to do.
export function Hints({ children }) {
  return <ul className="help-hints">{children}</ul>;
}

export function HintRow({ level, message, children }) {
  return (
    <li>
      <Hint level={level}>{message}</Hint>
      {children && <span className="help-why">{children}</span>}
    </li>
  );
}
