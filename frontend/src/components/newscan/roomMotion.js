import { useEffect, useState } from "react";
import { liteMode } from "../../utils/motion";
import { readSetting, writeSetting } from "../../utils/storage";

// Whether the New scan page's room turns, and whether it is paused: small hooks without the room
// itself, so the page (pages/Scan.jsx) can ask them without loading the room's drawing code,
// which only a computer or tablet gets (pages/ScanPoster.jsx, loaded on demand).

// The turning 3D room: a computer (a mouse), not lite, full motion. Followed live, so turning on
// "reduce motion" stops it. The page asks too: only the turning room has a pause button.
const HEAVY = "(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)";
export function useHeavyRoom() {
  const [lite] = useState(liteMode);
  const [matches, setMatches] = useState(() => window.matchMedia?.(HEAVY).matches ?? false);
  useEffect(() => {
    const list = window.matchMedia?.(HEAVY);
    if (!list) return;
    const update = () => setMatches(list.matches);
    list.addEventListener?.("change", update);
    return () => list.removeEventListener?.("change", update);
  }, []);
  return !lite && matches;
}

const PAUSED_KEY = "roomreset.newscan.paused";

// Whether the turning room is paused, remembered in this browser (utils/storage.js: where storage
// is blocked, the choice lasts while the page is open). Returns [paused, setPaused].
export function usePausedRoom() {
  const [paused, setPaused] = useState(() => readSetting(PAUSED_KEY) === "1");
  function set(next) {
    setPaused(next);
    writeSetting(PAUSED_KEY, next ? "1" : "0");
  }
  return [paused, set];
}
