import "./scan.css";

// The instruction over the camera, the same in both scanning modes: one at a time, dark glass for
// what to do next, red (level "warn") for what to fix first, green ("ok") when done. `compact`:
// the small copy the tutorials show in their lists (help/parts.jsx).
export default function HintPill({ level = "info", compact = false, className = "", children }) {
  const Tag = compact ? "span" : "div";
  return <Tag className={`scan-pill ${level === "warn" || level === "ok" ? level : ""} ${compact ? "compact" : ""} ${className}`.trim()}>{children}</Tag>;
}
