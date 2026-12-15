import { useEffect, useRef } from "react";

// What a press on a My scans card does besides opening it (pages/ScanList.jsx). Pointer events,
// one handler for the List rows and the Full cards alike.
//
//   long press           (finger, pen or mouse) hold a card still for LONG_MS: choosing starts
//                        with that card ticked (onPick). The release that follows is no click
//                        (it would open the scan, or untick it again), the phone shows no link
//                        menu (and no text selection: App.css user-select, -webkit-touch-callout).
//                        A finger that moves first scrolls the page as always.
//   Ctrl/Cmd/Shift+click the same, at once (on a computer)
//   mouse drag           press a card and move it a few pixels: it lifts and follows the mouse,
//                        and the list makes room for it as it goes, as a sortable list does:
//                        - near a card's edge, or in the gap beside it: the place opens there
//                          at once, the other cards sliding into the order a drop would give
//                          (data-shift, --shift-x/y: `translate`). Only once the mouse is well
//                          into a card's edge (MOVE_SHARE, or past HYSTERESIS beyond its middle
//                          without `compare`), so a card that slid away never comes straight
//                          back under the mouse; and where the cards are is worked out from
//                          their places when the drag began, not from cards still sliding;
//                        - the middle of another card (`compare` on: the Scans tab): compare the
//                          two. That card is the target: data-drop="ok", or "refuse" when the two
//                          cannot be compared (check says why); the list stays as it is.
//                          Without `compare` (the Comparisons tab) every place over a card moves;
//                        - away from the list: everything goes back to where it was.
//                        Near the top or bottom of the window the list scrolls by itself. Letting
//                        go: onDrop(draggedId, targetId) to compare, onRefuse(reason), or
//                        onMove(draggedId, targetId, "before" | "after") for the order shown;
//                        where nothing changed, or Escape: nothing, the cards glide back. Only
//                        with a mouse: on a touch screen a long press chooses instead, and the
//                        selection bar compares and moves (it is also the way without dragging
//                        at all, WCAG 2.5.7).
//
// The cards that take part say so with data-card-id (ScanCard.jsx). The look and the motion are
// CSS (App.css, motion.css): pressed (data-pressing), lifted (data-dragging), the target
// (data-drop), going back (data-settling), making room (data-shift). They are set on the page
// directly, with CSS variables for where the cards are, so a pointer move never re-renders React.
//
// `root`: a ref to the element holding the cards. `on`: false while choosing (the cards are
// checkboxes then: a tap ticks). `drag`: whether a card can be dragged at all. `compare`: whether
// a drop on a card compares (else it only moves). check(draggedId, targetId): the reason two
// cannot be compared, or null. onHover(where) while lifted: undefined over no place (or the place
// it came from), { kind: "compare", reason } over a card's middle (reason null when it takes it),
// { kind: "move" } while the list shows a new place; onLift(true/false) when a drag starts and
// ends. onMove is called while the cards still stand where the drag showed them, so the page can
// note where they are (utils/flip.js) and glide the lifted one from there into its new place.
const LONG_MS = 450; // a little under the phone's own long press (about 500 ms)
const CUE_MS = 120; // a tap is shorter: only a press held this long shows that it is a press
const SLOP = 8; // px a press may wander and still be a press; a mouse moving further drags
const EDGE = 64; // px from the window's top or bottom where the list scrolls by itself
const HEADER = 56; // the sticky header bar (App.css)
const SETTLE_MS = 400; // longest settle animation (motion.css), then it is tidied up anyway
const MOVE_SHARE = 0.25; // the part of a card at each end (along the list) where a drop moves it
const HYSTERESIS = 0.15; // without compare: how far past a card's middle the mouse must be to pass it
const GAP_REACH = 40; // px from a card that still counts as the gap beside it

const IGNORE = "button, input, select, textarea, form, label, .delete-scan";

export function useCardGestures(root, { on, drag: canDrag, compare: canCompare = true, check, onPick, onDrop, onMove, onRefuse, onHover, onLift }) {
  const callbacks = useRef();
  callbacks.current = { check, onPick, onDrop, onMove, onRefuse, onHover, onLift };

  useEffect(() => {
    const box = root.current;
    if (!on || !box) return;
    let press = null;
    let frame = 0;

    const cardAt = (target) => {
      if (target.closest(IGNORE)) return null;
      const card = target.closest("[data-card-id]");
      return card && box.contains(card) ? card : null;
    };

    function down(event) {
      if (press || !event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
      if (event.ctrlKey || event.metaKey || event.shiftKey) return; // a click that picks (below)
      const card = cardAt(event.target);
      if (!card) return;
      const mouse = event.pointerType === "mouse";
      press = { card, id: card.dataset.cardId, pointer: event.pointerId, mouse, x0: event.clientX, y0: event.clientY, x: event.clientX, y: event.clientY, scroll0: scrollY, lifted: false, drop: null };
      press.cue = setTimeout(() => card.setAttribute("data-pressing", ""), CUE_MS);
      press.timer = setTimeout(longPress, LONG_MS);
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
      document.addEventListener("pointercancel", cancel);
      document.addEventListener("keydown", key, true);
      document.addEventListener("contextmenu", menu, true);
      addEventListener("scroll", follow, { passive: true });
    }

    function longPress() {
      if (!press || press.lifted) return;
      const { id } = press;
      ignoreRelease();
      finish();
      callbacks.current.onPick(id);
    }

    function move(event) {
      if (!press || event.pointerId !== press.pointer) return;
      press.x = event.clientX;
      press.y = event.clientY;
      if (!press.lifted) {
        if (Math.hypot(press.x - press.x0, press.y - press.y0) <= SLOP) return;
        if (press.mouse && canDrag) lift();
        else finish(); // a finger scrolling, or nothing to drag
        return;
      }
      follow();
    }

    function lift() {
      press.lifted = true;
      clearTimeout(press.timer);
      clearTimeout(press.cue);
      const { card } = press;
      card.removeAttribute("data-pressing");
      clearTimeout(settling.get(card)); // picked up again while it was still going back
      card.removeAttribute("data-settling");
      card.setAttribute("data-dragging", "");
      box.setAttribute("data-drag-active", "");
      press.list = snapshot(card);
      callbacks.current.onLift?.(true);
      follow();
      frame = requestAnimationFrame(autoScroll);
    }

    // The lifted card where the mouse is (the page may have scrolled since: the card moved with
    // it, the mouse did not), and where it would land: the list makes room for it there.
    function follow() {
      if (!press?.lifted) return;
      press.card.style.setProperty("--drag-x", `${press.x - press.x0}px`);
      press.card.style.setProperty("--drag-y", `${press.y - press.y0 + scrollY - press.scroll0}px`);
      const drop = landing();
      const old = press.drop;
      if (old?.card === drop?.card && old?.at === drop?.at) return;
      old?.card?.removeAttribute("data-drop");
      press.drop = drop;
      if (drop?.card) {
        drop.reason = callbacks.current.check(press.id, drop.card.dataset.cardId);
        drop.card.setAttribute("data-drop", drop.reason ? "refuse" : "ok");
        return callbacks.current.onHover?.({ kind: "compare", reason: drop.reason });
      }
      const at = drop?.at ?? press.list.from;
      if (at !== press.list.at) makeRoom(press.list, at);
      callbacks.current.onHover?.(at === press.list.from ? undefined : { kind: "move" });
    }

    // Where a drop would go now: { card } to compare with that card, { at } for the place among the
    // other cards of its section (0: first … others.length: last), or null: nowhere (the place it
    // came from). Worked out from where the cards were when the drag began, moved by the room made
    // since (rectOf), in page coordinates: nothing jitters while the cards slide, or as it scrolls.
    function landing() {
      const list = press.list;
      const x = press.x + scrollX;
      const y = press.y + scrollY;
      const along = (r) => (list.axis === "x" ? (x - r.left) / r.width : (y - r.top) / r.height);
      const lead = canCompare ? MOVE_SHARE : 0.5 - HYSTERESIS;
      const trail = canCompare ? 1 - MOVE_SHARE : 0.5 + HYSTERESIS;
      // Over a card of its own section, as the list shows it now.
      for (const [m, card] of list.others.entries()) {
        const r = rectOf(list, card);
        if (x < r.left || x > r.right || y < r.top || y > r.bottom) continue;
        const share = along(r);
        if (canCompare && share > MOVE_SHARE && share < 1 - MOVE_SHARE) return { card };
        // Well into its leading edge: the place before it; its trailing edge: after it. In
        // between (and over the place just made) the place stays.
        return { at: share < lead ? m : share > trail ? m + 1 : list.at };
      }
      // Over the place the list made for it: it stays.
      const slot = rectOf(list, press.card);
      if (x >= slot.left && x <= slot.right && y >= slot.top && y <= slot.bottom) return { at: list.at };
      // Over a card of the other section (In progress / Finished): compare, never move there.
      const under = document.elementFromPoint(press.x, press.y)?.closest("[data-card-id]");
      if (under && under !== press.card && box.contains(under) && !list.others.includes(under)) return canCompare ? { card: under } : null;
      // In a gap: the card nearest, if near enough; before it or after it, by the side.
      let best = null;
      let bestDistance = GAP_REACH;
      for (const [m, card] of list.others.entries()) {
        const r = rectOf(list, card);
        const distance = Math.hypot(Math.max(r.left - x, 0, x - r.right), Math.max(r.top - y, 0, y - r.bottom));
        if (distance < bestDistance) [best, bestDistance] = [{ m, r }, distance];
      }
      if (!best) return null; // away from the list
      const { m, r } = best;
      const before = list.axis === "x" ? x < r.left : y < r.top;
      const beyond = list.axis === "x" ? x > r.right : y > r.bottom;
      return { at: before ? m : beyond ? m + 1 : list.at };
    }

    function autoScroll() {
      if (!press?.lifted) return;
      const top = HEADER + EDGE - press.y;
      const bottom = press.y - (innerHeight - EDGE);
      if (top > 0) scrollBy(0, -Math.ceil(top / 6));
      else if (bottom > 0) scrollBy(0, Math.ceil(bottom / 6));
      frame = requestAnimationFrame(autoScroll);
    }

    function up(event) {
      if (!press || event.pointerId !== press.pointer) return;
      const { lifted, drop, id, list } = press;
      if (!lifted) return finish(); // a click or a tap: the card opens as always
      ignoreClick(); // letting go of a dragged card is no click on it
      if (!drop?.card && list.at !== list.from) {
        // The order shown is kept. First the page notes where everything is (the cards where the
        // drag showed them, the lifted one where it was let go), then they let go of their
        // places, and the page glides the lifted one into its new place.
        const [targetId, place] = list.at < list.others.length ? [list.others[list.at].dataset.cardId, "before"] : [list.others.at(-1).dataset.cardId, "after"];
        callbacks.current.onMove?.(id, targetId, place);
        return finish({ moved: true });
      }
      finish();
      if (drop?.reason) callbacks.current.onRefuse?.(drop.reason);
      else if (drop?.card) callbacks.current.onDrop(id, drop.card.dataset.cardId);
    }

    function cancel(event) {
      if (press && event.pointerId === press.pointer) finish();
    }

    // Escape puts a lifted card back; it stops here, so nothing else on the page answers it too.
    // The button is still down: letting go of it then is no click (on the card going back).
    function key(event) {
      if (event.key !== "Escape" || !press?.lifted) return;
      event.preventDefault();
      event.stopPropagation();
      ignoreRelease();
      finish();
    }

    // A phone's long press can come first (its link menu): it is ours all the same.
    function menu(event) {
      if (!press || press.mouse) return;
      event.preventDefault();
      longPress();
    }

    // `moved`: it was let go in a new place: no gliding back to the old one.
    function finish({ moved = false } = {}) {
      if (!press) return;
      const { card, drop, lifted, timer, cue, list } = press;
      clearTimeout(timer);
      clearTimeout(cue);
      cancelAnimationFrame(frame);
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", cancel);
      document.removeEventListener("keydown", key, true);
      document.removeEventListener("contextmenu", menu, true);
      removeEventListener("scroll", follow);
      card.removeAttribute("data-pressing");
      press = null;
      if (!lifted) return;
      drop?.card?.removeAttribute("data-drop");
      box.removeAttribute("data-drag-active");
      if (moved) {
        // The page has the new order: the room made goes at once (the cards are in their places).
        list.others.forEach(unshift);
        card.removeAttribute("data-dragging");
        card.style.removeProperty("--drag-x");
        card.style.removeProperty("--drag-y");
      } else {
        // Put back: the cards glide back to their places (at once with less motion), and so does it.
        list.others.forEach(shiftBack);
        settle(card);
      }
      callbacks.current.onHover?.(undefined);
      callbacks.current.onLift?.(false);
    }

    // Ctrl/Cmd/Shift+click picks the card instead of opening it (in a new tab or window).
    function click(event) {
      if (!(event.ctrlKey || event.metaKey || event.shiftKey)) return;
      const card = cardAt(event.target);
      if (!card) return;
      event.preventDefault();
      event.stopPropagation();
      callbacks.current.onPick(card.dataset.cardId);
    }

    // No browser drag of a card's text or link either (the link has draggable=false too).
    const noNativeDrag = (event) => cardAt(event.target) && event.preventDefault();

    box.addEventListener("pointerdown", down);
    box.addEventListener("click", click, true);
    box.addEventListener("dragstart", noNativeDrag);
    return () => {
      box.removeEventListener("pointerdown", down);
      box.removeEventListener("click", click, true);
      box.removeEventListener("dragstart", noNativeDrag);
      finish();
    };
  }, [root, on, canDrag, canCompare]);
}

// Whether the cards around `card` run across ("x": a grid of several columns, the Full view on a
// wide screen) or down ("y": the List view, or one column).
function axisOf(card) {
  const grid = card.parentElement;
  const columns = grid ? getComputedStyle(grid).gridTemplateColumns.split(" ").filter(Boolean).length : 1;
  return columns > 1 ? "x" : "y";
}

// ---------- making room while a card is dragged ----------

// A card's box in page coordinates, from the layout (offsetLeft/Top): without the drag's, the
// press's or a glide's transforms.
function pageBox(el) {
  let left = 0;
  let top = 0;
  for (let node = el; node; node = node.offsetParent) {
    left += node.offsetLeft;
    top += node.offsetTop;
  }
  return { left, top, width: el.offsetWidth, height: el.offsetHeight };
}

// The lifted card's section as the drag began: its cards in order (`cards`), the others
// (`others`), the boxes of all of them, the axis, the place it came from (`from`, among the
// others) and the place shown now (`at`), and each card's shift for that place (`shifts`).
function snapshot(card) {
  const cards = [...card.parentElement.children].filter((el) => el.hasAttribute("data-card-id") && !el.hasAttribute("data-leaving"));
  cards.forEach(unshift); // one still gliding back from the last drag: in its place at once
  const boxes = new Map(cards.map((el) => [el, pageBox(el)]));
  const from = cards.indexOf(card);
  return { cards, others: cards.filter((el) => el !== card), card, boxes, axis: axisOf(card), from, at: from, shifts: new Map() };
}

// Where `card` is drawn now: its box moved by its shift (for the lifted card: the place made).
function rectOf(list, card) {
  const box = list.boxes.get(card);
  const shift = list.shifts.get(card) ?? { x: 0, y: 0 };
  const left = box.left + shift.x;
  const top = box.top + shift.y;
  return { left, top, width: box.width, height: box.height, right: left + box.width, bottom: top + box.height };
}

// Shows the lifted card's place at `at`: every other card slides to where the new order puts it
// (motion.css; at once with less motion or in lite mode). Across a grid of several columns each
// takes the box of the card that was in that place; down a list they stack, each as tall as it is.
function makeRoom(list, at) {
  const order = [...list.others];
  order.splice(at, 0, list.card);
  const first = list.boxes.get(list.cards[0]);
  const gap = list.cards.length > 1 ? list.boxes.get(list.cards[1]).top - (first.top + first.height) : 0;
  let top = first.top;
  order.forEach((el, j) => {
    const box = list.boxes.get(el);
    const slot = list.axis === "x" ? list.boxes.get(list.cards[j]) : { left: box.left, top };
    top += box.height + gap;
    const shift = { x: slot.left - box.left, y: slot.top - box.top };
    list.shifts.set(el, shift);
    if (el === list.card) return; // it follows the mouse; this is only the place kept for it
    clearTimeout(returning.get(el));
    el.setAttribute("data-shift", "");
    el.style.setProperty("--shift-x", `${shift.x}px`);
    el.style.setProperty("--shift-y", `${shift.y}px`);
  });
  list.at = at;
}

// A card that made room goes back to its place (gliding, with full motion), then is tidied up.
const returning = new WeakMap(); // card -> the timer that tidies it up
function shiftBack(el) {
  if (!el.hasAttribute("data-shift")) return;
  el.style.setProperty("--shift-x", "0px");
  el.style.setProperty("--shift-y", "0px");
  clearTimeout(returning.get(el));
  returning.set(el, setTimeout(() => unshift(el), SETTLE_MS));
}

// At once: after a drop the page has the new order, the cards are in their places already.
function unshift(el) {
  clearTimeout(returning.get(el));
  returning.delete(el);
  el.removeAttribute("data-shift");
  el.style.removeProperty("--shift-x");
  el.style.removeProperty("--shift-y");
}

// The card glides back to its place (motion.css: a transition of the two variables to 0, none
// with less motion), then the leftovers go.
const settling = new WeakMap(); // card -> the timer that tidies it up
function settle(card) {
  card.removeAttribute("data-dragging");
  card.setAttribute("data-settling", "");
  // A frame later, so the transition starts from where the card was let go.
  requestAnimationFrame(() => {
    card.style.setProperty("--drag-x", "0px");
    card.style.setProperty("--drag-y", "0px");
  });
  settling.set(
    card,
    setTimeout(() => {
      card.removeAttribute("data-settling");
      card.style.removeProperty("--drag-x");
      card.style.removeProperty("--drag-y");
    }, SETTLE_MS),
  );
}

// The click that follows letting go is none. It comes right after the pointerup (a finger's a
// little later than a mouse's); a real click that soon after is not possible.
function ignoreClick() {
  const swallow = (event) => {
    event.preventDefault();
    event.stopPropagation();
  };
  document.addEventListener("click", swallow, { capture: true, once: true });
  setTimeout(() => document.removeEventListener("click", swallow, { capture: true }), 300);
}

// After a long press (or Escape during a drag) the gesture's handlers are gone and the page may
// change under the finger (the cards turn into checkboxes), but the finger or button is still
// down: when it lets go, that is no click (it would untick the card again, or open it) and no menu.
function ignoreRelease() {
  const noMenu = (event) => event.preventDefault();
  const done = () => {
    document.removeEventListener("pointerup", done, true);
    document.removeEventListener("pointercancel", done, true);
    document.removeEventListener("contextmenu", noMenu, true);
    ignoreClick();
  };
  document.addEventListener("pointerup", done, true);
  document.addEventListener("pointercancel", done, true);
  document.addEventListener("contextmenu", noMenu, true);
}
