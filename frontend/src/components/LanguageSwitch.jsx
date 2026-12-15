import { LANGUAGES, setLanguage, useLanguage, useT } from "../i18n";
import { arrowKeys } from "../utils/keys";

// EN | DE in the header, next to the light/dark switch: a toggle like the app's other two-way
// switches (.mode-switch): a radiogroup, the arrow keys move between the two, and the chosen
// language's pill slides over (utils/motion.js). Each name is read out in its own language (lang).
export default function LanguageSwitch() {
  const language = useLanguage();
  const t = useT();
  return (
    <div className="mode-switch language-switch" role="radiogroup" aria-label={t("language.label")} onKeyDown={arrowKeys}>
      {LANGUAGES.map((code) => (
        <button
          key={code}
          type="button"
          role="radio"
          lang={code}
          aria-checked={language === code}
          tabIndex={language === code ? 0 : -1}
          className={language === code ? "active" : ""}
          aria-label={code === "en" ? "English" : "Deutsch"}
          onClick={() => setLanguage(code)}
        >
          {code.toUpperCase()}
        </button>
      ))}
    </div>
  );
}
