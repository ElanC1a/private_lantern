import { useEffect, useRef } from "react";

// Keyboard focus helpers.

// When `key` changes (a page's phase: uploading, scanning, done…), the button that was pressed is
// often gone, and the browser drops the focus to the page's start: a keyboard or screen reader
// user is lost. Then (and only then: never pull the focus away from where someone is) move it to
// `ref`, the part of the page that took the button's place. A frame later, after React has drawn it.
// Only when `key` changes, not when the page opens: on arrival the focus is at the page's start too,
// and the first Tab must reach "Skip to content" (WCAG 2.4.3; after a link, Layout.jsx moves it to
// the page). Compared with the last key, not a "first time" flag: React's StrictMode runs effects
// twice on mount during development.
export function useKeepFocus(ref, key) {
  const last = useRef(key);
  useEffect(() => {
    if (last.current === key) return;
    last.current = key;
    const frame = requestAnimationFrame(() => {
      // Lost: on the page itself, or still on a button that is going away (inert while its exit
      // animation plays, as the selection bar's Cancel: the browser drops the focus from it later).
      const at = document.activeElement;
      const lost = !at || at === document.body || Boolean(at.closest?.("[inert]"));
      if (lost) ref.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
}

const FOCUSABLE = 'a[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

// Keeps Tab and Shift+Tab inside `box` (a view laid over the page, like the 3D view on the whole
// screen): from the last control back to the first, and the other way. Call it from the box's onKeyDown.
export function trapTab(event, box) {
  if (event.key !== "Tab" || !box) return;
  const items = [...box.querySelectorAll(FOCUSABLE)].filter((el) => el.getClientRects().length > 0);
  if (box.matches(FOCUSABLE)) items.unshift(box);
  if (!items.length) return;
  const first = items[0];
  const last = items.at(-1);
  const at = document.activeElement;
  if (event.shiftKey && (at === first || !box.contains(at))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (at === last || !box.contains(at))) {
    event.preventDefault();
    first.focus();
  }
}

// Everything but `el` and its ancestors becomes inert (no focus, no clicks; older browsers ignore
// it, a Tab trap and a full-screen layer cover for them) and aria-hidden (screen readers stay in
// `el`): a modal layer without the native dialog (HelpButton.jsx), the full-screen scan view.
// keepLive: live regions outside stay as they are (what they say is still heard). Returns the undo.
export function inertOutside(el, { keepLive = false } = {}) {
  const changed = [];
  for (let node = el; node.parentElement && node !== document.body; node = node.parentElement) {
    for (const other of node.parentElement.children) {
      if (other === node || other.tagName === "SCRIPT") continue;
      if (keepLive && other.matches('[aria-live], [role="status"], [role="alert"], [role="log"]')) continue;
      changed.push([other, other.inert, other.getAttribute("aria-hidden")]);
      other.inert = true;
      other.setAttribute("aria-hidden", "true");
    }
  }
  return () => {
    for (const [other, inert, hidden] of changed) {
      other.inert = inert;
      if (hidden == null) other.removeAttribute("aria-hidden");
      else other.setAttribute("aria-hidden", hidden);
    }
  };
}

// While `active`, the page outside `ref` is out of reach (inertOutside): for a view laid over the
// whole page, as the camera view while scanning (pages/LiveScan.jsx, pages/XrScan.jsx). Its Tab
// trap (trapTab) keeps the keyboard in; this keeps a screen reader in too (WCAG 1.3.2, 4.1.2).
// An effect, not a layout effect: a "?" dialog open inside the view (HelpButton, contained) undoes
// its own inert first when the view goes, so the page is not left inert by its undo.
export function useInertOutside(ref, active) {
  useEffect(() => {
    if (!active || !ref.current) return;
    return inertOutside(ref.current, { keepLive: true });
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps
}

// The page keeps its place but does not scroll behind a layer over it (a dialog, the header's
// menu on a phone). The scrollbar's width (on a computer) is kept as padding, so the page does
// not shift sideways. Returns the undo.
export function lockScroll() {
  const html = document.documentElement;
  const body = document.body;
  const before = { overflow: html.style.overflow, padding: body.style.paddingRight };
  const scrollbar = window.innerWidth - html.clientWidth;
  html.style.overflow = "hidden";
  if (scrollbar > 0) body.style.paddingRight = `${scrollbar}px`;
  return () => {
    html.style.overflow = before.overflow;
    body.style.paddingRight = before.padding;
  };
}
