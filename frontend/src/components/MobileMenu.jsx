import { useLayoutEffect, useRef, useState } from "react";
import { NavLink, useLocation } from "react-router";
import { useT } from "../i18n";
import { inertOutside, lockScroll, trapTab } from "../utils/focus";
import { usePresence } from "../utils/motion";

// Where the header is too narrow for its links (a phone): the same width as the
// "compact header" media query in App.css; change both together.
export const COMPACT_HEADER = "(max-width: 519px)";

// The header's links on a phone: a menu button at the header's right end, which opens a sheet of
// the links under the header, over the dimmed page. Shown only below COMPACT_HEADER (App.css); on
// a wider screen the links sit in the header itself (Layout.jsx) and this is display: none.
//
// A disclosure (the button says aria-expanded and which sheet it opens) that covers the page, so
// it acts like a modal one while open: the focus moves to the first link, Tab stays in the header
// (its menu button closes it again, EN | DE and light/dark stay usable), the page behind is inert
// and does not scroll. Esc, a tap on the dimmed page and the menu button close it and give the
// focus back to the menu button; a link closes it and Layout.jsx moves the focus to the new page.
//
//   header  ref to the <header>: what stays in reach while the sheet is open
export default function MobileMenu({ header }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const button = useRef(null);
  const layer = useRef(null);
  const sheet = useRef(null);
  // Stays on the page while its closing animation plays (motion.css), inert meanwhile.
  const { mounted, leaving } = usePresence(open, layer);

  // Moved to another page some other way (the browser's back button): closed. React's "adjust
  // state while rendering", so it closes in the same render as the new page.
  const { pathname } = useLocation();
  const [shownPath, setShownPath] = useState(pathname);
  if (shownPath !== pathname) {
    setShownPath(pathname);
    if (open) setOpen(false);
  }

  function close() {
    setOpen(false);
    button.current?.focus({ preventScroll: true });
  }

  // A layout effect: the page is in reach again (its undo) before Layout.jsx's effect moves the
  // focus to the new page after a link.
  useLayoutEffect(() => {
    if (!open) return;
    const box = header.current;
    // keepLive: "Deleted … Undo" and other messages outside are still heard
    const undo = [inertOutside(box, { keepLive: true }), lockScroll()];
    sheet.current?.querySelector("a")?.focus({ preventScroll: true });
    function onKeyDown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        button.current?.focus({ preventScroll: true });
      } else trapTab(event, box);
    }
    // Turned or widened past the breakpoint: the sheet is gone (display: none), so it closes.
    const compact = matchMedia(COMPACT_HEADER);
    const onResize = () => !compact.matches && setOpen(false);
    document.addEventListener("keydown", onKeyDown);
    compact.addEventListener("change", onResize);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      compact.removeEventListener("change", onResize);
      undo.forEach((fn) => fn());
    };
  }, [open, header]);

  function onLink(event) {
    setOpen(false);
    // The page you are on: nothing changes, so the focus goes back to the menu button.
    if (event.currentTarget.getAttribute("aria-current") === "page") button.current?.focus({ preventScroll: true });
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        className="menu-button"
        aria-label={t("nav.menu")}
        aria-expanded={open}
        aria-controls="site-menu"
        onClick={() => (open ? close() : setOpen(true))}
      >
        {/* Two lines that turn into a cross while open (App.css, motion.css) */}
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true" focusable="false">
          <path className="menu-line menu-line-top" d="M4 8.5h16" />
          <path className="menu-line menu-line-bottom" d="M4 15.5h16" />
        </svg>
      </button>
      <div
        ref={layer}
        id="site-menu"
        className="menu-layer"
        hidden={!mounted}
        data-leaving={leaving ? "" : undefined}
        inert={leaving}
      >
        {/* The dimmed page: a tap on it closes the menu (a pointer-only shortcut; Esc and the menu
            button do the same from the keyboard). */}
        <div className="menu-scrim" onClick={() => open && close()} />
        <nav ref={sheet} className="menu-sheet" aria-label={t("nav.label")}>
          {/* New scan first, as in the header on a wide screen */}
          <NavLink to="/scan" onClick={onLink}>
            {t("nav.newScan")}
          </NavLink>
          <NavLink to="/scans" onClick={onLink}>
            {t("nav.myScans")}
          </NavLink>
          <NavLink to="/about" className="menu-secondary" onClick={onLink}>
            {t("footer.about")}
          </NavLink>
        </nav>
      </div>
    </>
  );
}
