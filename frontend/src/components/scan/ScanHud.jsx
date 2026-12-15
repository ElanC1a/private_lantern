import { useEffect, useRef, useState } from "react";
import { useT } from "../../i18n";
import HintPill from "./HintPill";
import "./scan.css";

// Everything shown over the camera while scanning, laid out the same in the Live and AR modes
// (pages/LiveScan.jsx, pages/XrScan.jsx); the pages only say what goes in each slot:
//
//   stats      the top bar, left: [{ key, text, tone }] chips. First the frames, then the
//              directions or walls filmed, then what is the mode's own. tone: "warn" (red,
//              something failed) or "ok" (green, done).
//   recording  a breathing dot before the first chip while frames are being taken
//   help       the "?" (LiveHelp / ArHelp, tone "dark", className "scan-help"), top right
//   alert      a problem that stays (AR: why the last upload failed), under the chips, red
//   hint       the instruction ({ code, message, level, turn }), one at a time, above the map;
//              `turn` also shows an arrow at the edge of the screen
//   status     what a screen reader hears now (polite); the hint's message when not given
//   map        the map (CoverageMap.jsx), bottom left
//   finish     { label, onClick, ref, ready }: the Finish button, bottom right; `ready` (the scan
//              has what it needs) swells it once when it turns true
//   flash      a count, bumped for every frame kept: a short white flash around the screen (at
//              most one every FLASH_MS, so it never flickers). No vibration, on purpose.
//   debug      ?debug=1: a line of numbers (or null)
const FLASH_MS = 350; // as long as the flash lasts (scan.css)

export default function ScanHud({ stats = [], recording = false, help = null, alert = null, hint = null, status, map = null, finish, flash = 0, debug = null }) {
  const t = useT();
  const flashKey = useFlash(flash);
  const spoken = status ?? hint?.message ?? "";
  return (
    <div className="scan-hud">
      {flashKey > 0 && <div key={flashKey} className="scan-flash" aria-hidden="true" />}
      <div className="scan-top">
        <ul className="scan-stats" aria-label={t("recording.hud.status")}>
          {stats.map((chip, i) => (
            <li key={chip.key} className={`scan-chip scan-glass ${chip.tone ?? ""}`}>
              {i === 0 && recording && <span className="scan-rec" role="img" aria-label={t("recording.hud.recording")} />}
              {/* keyed by the value: a new number brightens in (motion.css), opacity only */}
              <span key={chip.text} className="scan-chip-value">
                {chip.text}
              </span>
            </li>
          ))}
        </ul>
        {alert && (
          <div className="scan-alert" role="alert">
            {alert}
          </div>
        )}
      </div>
      {help}
      {debug && <div className="scan-debug">{debug}</div>}
      {hint?.turn != null && (
        <div className={`scan-arrow scan-glass ${hint.turn > 0 ? "right" : "left"}`} aria-hidden="true">
          {hint.turn > 0 ? "›" : "‹"}
        </div>
      )}
      {/* What to do now, read out by a screen reader as it changes */}
      <p className="sr-only" role="status">
        <span lang={status == null ? hint?.lang : undefined}>{spoken}</span>
      </p>
      <div className="scan-bottom">
        {hint && (
          <HintPill key={hint.code} level={hint.level}>
            <span lang={hint.lang}>{hint.message}</span>
          </HintPill>
        )}
        <div className="scan-controls">
          {map}
          {finish && (
            <button className={`button scan-finish${finish.ready ? " ready" : ""}`} onClick={finish.onClick} ref={finish.ref}>
              {finish.label}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// The key of the flash to show: follows `count`, but at most once every FLASH_MS.
function useFlash(count) {
  const [key, setKey] = useState(0);
  const last = useRef(0);
  useEffect(() => {
    if (!count) return;
    const now = performance.now();
    if (now - last.current < FLASH_MS) return;
    last.current = now;
    setKey((k) => k + 1);
  }, [count]);
  return key;
}
