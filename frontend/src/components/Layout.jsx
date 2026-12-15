import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";
import ErrorBoundary from "./ErrorBoundary";
import ThemeToggle from "./ThemeToggle";
import LanguageSwitch from "./LanguageSwitch";
import BrandMark from "./BrandMark";
import MobileMenu from "./MobileMenu";
import { useT } from "../i18n";
import Footer from "./Footer";
import UndoBar from "./UndoBar";

export default function Layout() {
  const t = useT();
  const main = useRef(null);
  const header = useRef(null);
  const { pathname } = useLocation();
  const shownPath = useRef(pathname);
  // Moved to another page by a link: the new page fades in (.page-enter, motion.css; <main> is
  // keyed by the path, so each page gets a fresh one and the animation plays). Not on arrival.
  const [arrivedAt] = useState(pathname);
  const [moved, setMoved] = useState(false);
  if (!moved && pathname !== arrivedAt) setMoved(true);

  // A link in this app swaps the page without a reload, so a keyboard or screen reader user
  // would stay on the link they pressed. Move them to the new page's content instead.
  // Not on arrival: the browser starts at the top by itself, and the first Tab must reach "Skip to
  // content". (Compared with the last path, not a "first time" flag: React's StrictMode runs this
  // twice on arrival during development, and the second run focused the page, skipping the header.)
  useEffect(() => {
    if (shownPath.current === pathname) return;
    shownPath.current = pathname;
    main.current?.focus({ preventScroll: true });
  }, [pathname]);

  return (
    // .shell is as tall as the screen, so the footer sits at the bottom even on a short page
    <div className="shell">
      {/* First stop of the Tab key, hidden until then: jumps over the header's links. */}
      <a href="#main" className="skip-link">
        {t("nav.skip")}
      </a>
      <header className="header" ref={header}>
        {/* The name on a wide screen; on a phone only the mark, so EN | DE, light/dark and the
            menu button fit beside it (App.css, "compact header"). */}
        <Link to="/" className="logo" aria-label={t("nav.home")}>
          <span className="logo-word">ROOMRESET</span>
          <BrandMark className="logo-mark" size={30} small />
        </Link>
        {/* New scan first: it is where everyone starts; My scans is where they come back to. */}
        <nav className="nav" aria-label={t("nav.label")}>
          <NavLink to="/scan">{t("nav.newScan")}</NavLink>
          <NavLink to="/scans">{t("nav.myScans")}</NavLink>
        </nav>
        {/* EN | DE and light/dark, together at the right end of the header; on a phone the menu
            button with the links above, after them */}
        <div className="header-tools">
          <LanguageSwitch />
          <ThemeToggle />
          <MobileMenu header={header} />
        </div>
      </header>
      {/* tabIndex -1: can be focused by the code above and the skip link, but is not a Tab stop */}
      <main key={pathname} className={`page${moved ? " page-enter" : ""}`} id="main" tabIndex={-1} ref={main}>
        {/* the page matching the current URL is shown here; a crash shows a message, not a blank page */}
        <ErrorBoundary key={pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
      <Footer />
      <UndoBar /> {/* "Deleted … Undo", on every page */}
    </div>
  );
}
