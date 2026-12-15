// A My scans card plays a keyframe animation only while it comes or goes, never at rest. The
// browser plays an element's keyframe animation again whenever the element is put into the page
// again, and React reorders a list by taking elements out and putting them back: a rise-in that
// stayed on every card (opacity 0 at its start) replayed on each card a drop or Alt+↑/↓ moved,
// and the cards vanished for a frame or more as they were let go. So every rule that gives a
// .scan-card an `animation` must ask for a passing state: data-arriving (ScanCard.jsx,
// utils/motion.js useArriving) or data-leaving (useLeaving).
//
//   node --test scripts/test-card-motion.mjs

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const PASSING = /\[data-(arriving|leaving)\]/;
const sheets = ["src/motion.css", "src/App.css", "src/index.css"].map((path) => [path, readFileSync(new URL(`../${path}`, import.meta.url), "utf8")]);

// The innermost rules (selector { declarations }), comments taken out; @media and @supports
// blocks are looked into.
function rules(css) {
  const plain = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...plain.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selector, body]) => ({ selector: selector.trim(), body }));
}

const animates = (body) => /(^|[;\s])animation(-name)?\s*:\s*(?!none\b)/.test(body);
// The compound selector for the card itself (the last one that names .scan-card).
const cardPart = (selector) => selector.split(/\s*[>+~]\s*|\s+/).filter((part) => part.includes(".scan-card") && !/\.scan-card-/.test(part.replace(/\.scan-card(?![-\w])/g, ""))).at(-1);

test("no card animation stays on a card at rest", () => {
  let checked = 0;
  for (const [path, css] of sheets) {
    for (const { selector, body } of rules(css)) {
      if (!animates(body)) continue;
      for (const one of selector.split(",")) {
        const part = cardPart(one.trim());
        if (!part || !/\.scan-card(?![-\w])/.test(part)) continue;
        checked++;
        assert.match(part, PASSING, `${path}: "${one.trim()}" animates a card without data-arriving or data-leaving`);
      }
    }
  }
  assert.ok(checked >= 3, `found only ${checked} card animations: has the stylesheet moved?`);
});

test("the check itself catches an animation on every card", () => {
  const bad = rules(":root .scan-grid > .scan-card { animation: motion-rise-in 300ms backwards; }");
  assert.equal(bad.length, 1);
  assert.ok(animates(bad[0].body));
  assert.doesNotMatch(cardPart(bad[0].selector), PASSING);
});
