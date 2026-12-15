import { useId } from "react";
import { useT } from "../../i18n";
import { arrowKeys } from "../../utils/keys";
import "./ModeScale.css";

// The New scan page's choice of the way to scan (pages/Scan.jsx): the three ways set as one block
// of type, UPLOAD, LIVE, AR, each word set to the same width, so the shorter the word, the larger
// and heavier it stands. Going down (along, on a phone) the words grow as the ways give more: the
// block's shape is the message. The chosen word is solid with an accent rule under it; the others
// are outlines (dimmer where this device cannot do the way). When the choice moves, the old word's
// ink drains and the new one's runs in, both in the direction the choice went (ModeScale.css).
//
// It is a radiogroup of real buttons (one Tab stop; the arrow keys pick the next or previous way,
// Home and End the first and last: utils/keys.js). Each button's name is the way and its tag
// ("Recommended", or why this device cannot), the same as the small print over each word. The
// words are SVG text with a fixed textLength (the same width in every font) and are hidden from
// screen readers; the button's name is plain text.
//
// Under each word, small tags say what the way adds to the one above it ("3D model", "+ Points",
// "+ Map", "+ Metres"): the list grows as the words do. Each radio's description (aria-describedby)
// says the whole of what the way gives, in words.
//
//   options   [{ key, label, tag, adds, gives, unavailable, recommended }], least capable first
//   value     the chosen key, or null (not decided yet)
//   onChange  called with a key
//   layout    "column" (the poster's block) or "rows" (a list as wide as the screen: a phone)

// Each word's box is 100 units wide; h is its cap height in those units, so the block grows down:
// 18, 33, 52. The font size is h / 0.73 (the usual system fonts' cap height is 0.70 to 0.73 em);
// at that size each word is a little wider than its box, so the fixed width sets it slightly
// condensed.
const WORDS = {
  upload: { text: "UPLOAD", h: 18 },
  live: { text: "LIVE", h: 33 },
  xr: { text: "AR", h: 52 },
};

export default function ModeScale({ options, value, onChange, label, layout = "column" }) {
  const t = useT();
  const index = options.findIndex((o) => o.key === value);
  const id = useId();
  return (
    <div role="radiogroup" aria-label={label ?? t("newscan.wayToScan")} className="mode-scale" data-layout={layout} onKeyDown={arrowKeys}>
      {options.map((o, i) => {
        const word = WORDS[o.key];
        const text = (cls) => (
          <text className={cls} x="0" y={word.h} textLength="100" lengthAdjust="spacingAndGlyphs" fontSize={(word.h / 0.73).toFixed(1)}>
            {word.text}
          </text>
        );
        return (
          <button
            key={o.key}
            type="button"
            role="radio"
            data-key={o.key}
            aria-checked={o.key === value}
            aria-describedby={o.gives ? `${id}-${o.key}` : undefined}
            // one Tab stop for the group: the chosen way, the first one while nothing is
            tabIndex={o.key === value || (index < 0 && i === 0) ? 0 : -1}
            className="mode-scale-way"
            data-unavailable={o.unavailable || undefined}
            data-recommended={o.recommended || undefined}
            style={{ "--h": word.h, "--i": i }}
            onClick={() => onChange(o.key)}
          >
            <span className="mode-scale-meta" aria-hidden="true">
              <span className="mode-scale-no">{String(i + 1).padStart(2, "0")}</span>
              <span className="mode-scale-tag">{o.tag}</span>
            </span>
            <span className="mode-scale-ink" aria-hidden="true">
              <svg viewBox={`0 0 100 ${word.h}`} focusable="false">
                {/* a halo of the page colour, so the outline reads over the room's dots */}
                {text("mode-scale-halo")}
                {text("mode-scale-face")}
              </svg>
              {/* the chosen word's solid ink, over its outline: shown by a clip (ModeScale.css),
                  so it can drain out of one word and run into the next */}
              <svg className="mode-scale-fill" viewBox={`0 0 100 ${word.h}`} focusable="false">
                {text("mode-scale-solid")}
              </svg>
            </span>
            {o.adds?.length > 0 && (
              <span className="mode-scale-adds" aria-hidden="true">
                {o.adds.map((a) => (
                  <span key={a} className="mode-scale-add">
                    {a.startsWith("+ ") ? (
                      <>
                        <span className="mode-scale-plus">+</span>
                        {a.slice(1)}
                      </>
                    ) : (
                      a
                    )}
                  </span>
                ))}
              </span>
            )}
            <span className="sr-only">
              {o.label}, {o.tag}
            </span>
          </button>
        );
      })}
      {/* what each way gives, said as its radio's description */}
      <div hidden>
        {options.map((o) => o.gives && <span key={o.key} id={`${id}-${o.key}`}>{o.gives}</span>)}
      </div>
    </div>
  );
}
