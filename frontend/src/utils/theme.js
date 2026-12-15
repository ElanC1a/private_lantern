import { useEffect, useState } from "react";
import { flushSync } from "react-dom";
import { liteMode, reducedMotion } from "./motion";
import { readSetting, writeSetting } from "./storage";

// Light / dark mode.
// The colours live in index.css; this only sets <html data-theme="light|dark">.
// index.html already set it once before the page was drawn; this hook keeps it up to date.

const KEY = "roomreset.theme";
const systemDark = () => matchMedia("(prefers-color-scheme: dark)").matches;

function apply(theme) {
  document.documentElement.dataset.theme = theme;
  // the colour of the phone's status bar / browser bar (index.html has one tag for each system
  // setting; the theme chosen here wins over both)
  for (const meta of document.querySelectorAll('meta[name="theme-color"]')) meta.content = theme === "dark" ? "#000000" : "#ffffff";
}

export function useTheme() {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || (systemDark() ? "dark" : "light"));

  // As long as you never pressed the button, follow the system setting when it changes
  // (e.g. a phone switching to dark in the evening).
  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (readSetting(KEY)) return;
      const next = media.matches ? "dark" : "light";
      apply(next);
      setTheme(next);
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  // `from`: the switch that was pressed (optional). Where the browser can (View Transitions),
  // the new colours spread from it in a growing circle (motion.css: motion-theme-circle); elsewhere,
  // with less motion asked for and in lite mode (a picture of the whole page is costly), they
  // change at once.
  function toggle(from) {
    const next = theme === "dark" ? "light" : "dark";
    writeSetting(KEY, next);
    const swap = () => {
      apply(next);
      flushSync(() => setTheme(next)); // the switch's icon too, before the browser takes its picture
    };
    if (!from || !document.startViewTransition || reducedMotion() || liteMode()) {
      swap();
      return;
    }
    // The browser takes a picture of the page, swaps the theme, then shows the new page through a
    // circle that grows from the switch until it covers the far corner. Changing the theme is
    // rare, so it may take a little longer than an ordinary control (400ms).
    const { left, top, width, height } = from.getBoundingClientRect();
    const x = left + width / 2;
    const y = top + height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    const root = document.documentElement;
    root.style.setProperty("--theme-x", `${x}px`);
    root.style.setProperty("--theme-y", `${y}px`);
    root.style.setProperty("--theme-r", `${radius}px`);
    root.classList.add("theme-switching"); // motion.css: the circle instead of the browser's crossfade
    const transition = document.startViewTransition(swap);
    transition.ready.catch(() => {}); // skipped (e.g. the tab was hidden): the theme has changed all the same
    transition.finished.finally(() => {
      root.classList.remove("theme-switching");
      for (const name of ["--theme-x", "--theme-y", "--theme-r"]) root.style.removeProperty(name);
    });
  }

  return { theme, toggle };
}
