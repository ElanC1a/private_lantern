import { useCallback, useLayoutEffect, useRef } from "react";
import { EASE_OUT, liteMode, reducedMotion } from "./motion";

// Entries that change places glide to their new places instead of jumping (FLIP: First, Last,
// Invert, Play). capture() just before the change notes where every element with data-flip-id
// under `root` is; after React has drawn the new order, each one that moved starts where it was
// and slides to where it is now (Web Animations, on `transform`: the drag uses `translate`, the
// press `scale`, so none of them undoes the other).
//
// A progressive extra: with less motion asked for, in lite mode (<html data-lite>), or where the
// browser has no Element.animate, capture() notes nothing and the entries simply are in their new
// places at once. Only a change that called capture() animates: a list loading again does not.
const DURATION = 320; // --motion-slow

export function useFlip(root) {
  const first = useRef(null);

  const capture = useCallback(() => {
    first.current = null;
    const box = root.current;
    if (!box || typeof box.animate !== "function" || reducedMotion() || liteMode()) return;
    const rects = new Map();
    for (const el of box.querySelectorAll("[data-flip-id]")) rects.set(el.dataset.flipId, el.getBoundingClientRect());
    first.current = rects;
  }, [root]);

  // After every render; does something only after a capture().
  useLayoutEffect(() => {
    const rects = first.current;
    const box = root.current;
    if (!rects || !box) return;
    first.current = null;
    for (const el of box.querySelectorAll("[data-flip-id]")) {
      const was = rects.get(el.dataset.flipId);
      if (!was) continue;
      const now = el.getBoundingClientRect();
      const dx = was.left - now.left;
      const dy = was.top - now.top;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) continue;
      el.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: DURATION, easing: EASE_OUT, composite: "add" });
    }
  });

  return capture;
}
