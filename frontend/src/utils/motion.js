import { useLayoutEffect, useRef, useState } from "react";

// Motion is CSS: the animations live in motion.css, and React only adds or removes a class or a
// data-* attribute. This file holds the few things CSS cannot do alone:
//   - startSlidingPills: the chosen tab's pill slides from the old tab to the new one (it needs
//     to know where the old one was: the one animation left in JavaScript, see below);
//   - afterExit, usePresence, useLeaving: keep something that React takes away on the page while
//     its CSS exit animation plays, then let it go. Never in the way: what leaves is inert at
//     once (no clicks, no focus, hidden from screen readers), and where no animation runs (less
//     motion asked for, lite mode, an old browser) it goes at once, as without this.
// Everything is an extra: without it the page is the same, its changes happen at once.

// The --ease-out token from index.css. JavaScript cannot read a CSS variable inside
// element.animate(), so it is repeated here; change both together.
export const EASE_OUT = "cubic-bezier(0.23, 1, 0.32, 1)";

export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
// Lite mode (<html data-lite>, index.html): a weak device, so no extra motion either.
export const liteMode = () => document.documentElement.hasAttribute("data-lite");
const canAnimate = () => typeof Element !== "undefined" && "animate" in Element.prototype;

// ---------- the pill that slides between tabs ----------
// The header's tabs and every segmented control (.mode-switch) draw the chosen
// option's background as its ::before (App.css). When the chosen option changes, that background
// starts where the old option's was and slides over: you see where your choice went.
//
// Why not CSS: the options have different widths (their words), so where the pill must start is
// only known by measuring the old option. CSS could do it with anchor positioning (Chrome 125,
// Safari 26), far newer than the browsers this app supports; without it the pill just appears on
// the new option, which is what this does where element.animate() is missing.
//
// Watched once for the whole app, so no component has to do anything: React changes the
// buttons' `class`, and a MutationObserver sees the old option lose "active" and the new one
// gain it. Its callback runs after React's change but before the browser paints, so the pill is
// never drawn in the wrong place first (the "FLIP" trick: First, Last, Invert, Play).
//
// Only after a click or tap. Arrow keys move between options many times in a row, and motion on
// every key press makes a keyboard feel slow.

const GROUPS = ".nav, .mode-switch";
const PILL_MS = 250;

let lastPointer = -Infinity;

export function startSlidingPills() {
  if (!canAnimate() || typeof MutationObserver === "undefined") return;
  addEventListener("pointerdown", () => (lastPointer = performance.now()), { capture: true, passive: true });

  new MutationObserver((records) => {
    // A tab click (by mouse, finger or pen) usually changes the class within a few frames;
    // a page change by a link elsewhere ("New scan" button) moves the header's pill without one.
    if (performance.now() - lastPointer > 1000 || reducedMotion() || liteMode()) return;
    const lost = new Map(); // group -> the option that stopped being chosen
    const gained = [];
    for (const { target, oldValue } of records) {
      const group = target.parentElement?.closest(GROUPS);
      if (!group || target.parentElement !== group) continue;
      const was = (oldValue ?? "").split(/\s+/).includes("active");
      const is = target.classList.contains("active");
      if (was && !is) lost.set(group, target);
      if (!was && is) gained.push([group, target]);
    }
    for (const [group, option] of gained) {
      const from = lost.get(group);
      if (from?.isConnected) slide(from, option);
    }
  }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["class"], attributeOldValue: true });
}

function slide(from, to) {
  const a = from.getBoundingClientRect();
  const b = to.getBoundingClientRect();
  if (!b.width) return;
  // Tabs of different widths: the pill also grows or shrinks. Its width, not a scaleX, so the
  // round ends stay round. It is an absolutely placed pseudo-element, so nothing else moves.
  to.animate(
    [
      { transform: `translateX(${a.left - b.left}px)`, width: `${a.width}px` },
      { transform: "none", width: `${b.width}px` },
    ],
    { duration: PILL_MS, easing: EASE_OUT, pseudoElement: "::before" },
  );
}

// ---------- waiting for a CSS exit animation ----------

// How long the CSS exit animation (a keyframe animation, motion.css) of `el` runs, in ms; 0 when
// none does. Transitions do not count: an element's hover colours would keep it waiting.
const toMs = (time) => parseFloat(time) * (time.trim().endsWith("ms") ? 1 : 1000) || 0;
function exitMs(el) {
  if (typeof getComputedStyle !== "function") return 0;
  const style = getComputedStyle(el);
  const names = style.animationName.split(",");
  const delays = style.animationDelay.split(",");
  return Math.max(0, ...style.animationDuration.split(",").map((duration, i) => (names[i % names.length].trim() === "none" ? 0 : toMs(duration) + toMs(delays[i % delays.length]))));
}

// Calls `done` once `el`'s CSS exit animation (started by the caller, e.g. by setting
// data-leaving) has played; at once when CSS gives it none. Returns a function that stops waiting
// without calling `done` (the element came back, or the caller ends it itself).
// A timer backs up the "end" events, which never come for an element that is hidden or removed.
export function afterExit(el, done) {
  const ms = el ? exitMs(el) : 0;
  if (!ms) {
    done();
    return () => {};
  }
  let over = false;
  const finish = (event) => {
    if (over || (event && event.target !== el)) return; // not the end of a child's animation
    stop();
    done();
  };
  const events = ["animationend", "animationcancel"];
  for (const name of events) el.addEventListener(name, finish);
  const timer = setTimeout(finish, ms + 50);
  function stop() {
    over = true;
    clearTimeout(timer);
    for (const name of events) el.removeEventListener(name, finish);
  }
  return stop;
}

// One thing that comes and goes (`shown`): `mounted` keeps it on the page while it leaves,
// `leaving` says to draw it leaving (data-leaving, motion.css). `ref` is the element that plays
// the exit animation. Shown again while leaving: it stays, and comes back.
export function usePresence(shown, ref) {
  const [mounted, setMounted] = useState(shown);
  if (shown && !mounted) setMounted(true); // React's "adjust state while rendering"
  const leaving = mounted && !shown;
  useLayoutEffect(() => {
    if (!leaving) return;
    return afterExit(ref.current, () => setMounted(false));
  }, [leaving, ref]);
  return { mounted: mounted || shown, leaving };
}

// A list whose items can leave with an animation: returns [{ item, key, leaving }], the items
// that left still in their old places until their exit animation is over (`done(key)`, from the
// element's afterExit). `animate(item)` says whether a removed item leaves with an animation (a
// deleted scan) or at once (one the search filters out).
export function useLeaving(items, keyOf, animate = () => true) {
  const keys = items.map(keyOf).join("\n");
  const [before, setBefore] = useState({ keys, items });
  const [gone, setGone] = useState(() => new Map()); // key -> { item, after: key it followed }
  if (before.keys !== keys) {
    const now = new Set(items.map(keyOf));
    const next = new Map([...gone].filter(([key]) => !now.has(key))); // back again: not leaving
    before.items.forEach((item, i) => {
      const key = keyOf(item);
      if (!now.has(key) && !next.has(key) && animate(item)) next.set(key, { item, after: i > 0 ? keyOf(before.items[i - 1]) : null });
    });
    setBefore({ keys, items });
    setGone(next);
  }
  const list = items.map((item) => ({ item, key: keyOf(item), leaving: false }));
  for (const [key, { item, after }] of gone) {
    const at = after == null ? 0 : list.findIndex((entry) => entry.key === after) + 1;
    list.splice(at > 0 || after == null ? at : list.length, 0, { item, key, leaving: true });
  }
  const done = (key) =>
    setGone((map) => {
      if (!map.has(key)) return map;
      const next = new Map(map);
      next.delete(key);
      return next;
    });
  return [list, done];
}

// For an element in a useLeaving list: once it is leaving, wait for its exit animation, then
// `done()`. Use as useExit(ref, leaving, () => done(key)).
export function useExit(ref, leaving, done) {
  const latest = useRef(done);
  latest.current = done;
  useLayoutEffect(() => {
    if (!leaving) return;
    return afterExit(ref.current, () => latest.current());
  }, [leaving, ref]);
}

// Whether an element that React has just put on the page is still arriving: true from its first
// render until its CSS entrance animation (motion.css, on [data-arriving]) has played; false at
// once where none runs. For a list whose entries rise in: the browser plays an element's keyframe
// animation again whenever the element is put into the page again, and React reorders a list by
// taking elements out and putting them back (insertBefore). An entrance that stays on the
// element would replay, from opacity 0, on every card that a new order moves: a flash. Tied to
// this, it plays when the card comes and never again. `ref` is the element that plays it.
export function useArriving(ref) {
  const [arriving, setArriving] = useState(true);
  useLayoutEffect(() => afterExit(ref.current, () => setArriving(false)), [ref]);
  return arriving;
}

// Whether `value` has changed since the component first showed: an icon that swaps with a
// toggle gets the class .swap-in (motion.css) only then, so it does not swap in when the page
// opens. React's "adjust state while rendering", so the class is there on the first changed render.
export function useChanged(value) {
  const [first] = useState(value);
  const [changed, setChanged] = useState(false);
  if (!changed && value !== first) setChanged(true);
  return changed || value !== first;
}
