import { useChanged } from "../utils/motion";
import { useTheme } from "../utils/theme";
import { useT } from "../i18n";

// Round button in the header: shows a moon in light mode (press for dark), a sun in dark mode.
export default function ThemeToggle() {
  const { theme, toggle } = useTheme();
  const t = useT();
  const dark = theme === "dark";
  const label = dark ? t("theme.toLight") : t("theme.toDark");
  // A new icon for each theme (key), which turns into place once the theme was changed here.
  const swapped = useChanged(theme);

  return (
    <button type="button" className="theme-toggle" onClick={(event) => toggle(event.currentTarget)} aria-label={label} title={label}>
      <svg key={theme} className={swapped ? "swap-in" : undefined} width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {dark ? (
          <>
            <circle cx="12" cy="12" r="4.5" />
            <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
          </>
        ) : (
          <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z" />
        )}
      </svg>
    </button>
  );
}
