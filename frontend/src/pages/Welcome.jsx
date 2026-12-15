import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { playPop } from "../utils/sound";
import "./Welcome.css";
import { usePageTitle } from "../utils/page";
import { useT } from "../i18n";

const WORD = "ROOMRESET";

// The letters that start "moved", like furniture after an event.
// dx/dy are in em (1em = the font size), rot in degrees.
// They sit a full letter height away, so the arrow between them has room to be seen.
const MOVED = {
  0: { dx: -0.25, dy: -1.45, rot: -14 },
  3: { dx: 0.2, dy: 1.45, rot: 10 },
  5: { dx: 0.3, dy: -1.5, rot: 12 },
  8: { dx: 0.3, dy: 1.4, rot: -9 },
};

// When each phase starts (ms after the page opens).
// moved -> arrows draw in -> letters slide home -> settled (rest of the page fades in)
const TIMELINE = [
  ["arrows", 400],
  ["home", 2300],
  ["settled", 3300],
];

// The arrow layer is this much bigger than the word on every side (in em), so arrows
// that reach above or below the word are never cut off.
const PAD = 2;

// Less motion asked for, or lite mode (a weak device): the wordmark is shown settled, at once.
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches || document.documentElement.hasAttribute("data-lite");

export default function Welcome() {
  usePageTitle(null);
  const t = useT();
  const [run, setRun] = useState(0); // bumping this remounts the wordmark, which replays it
  const [revealed, setRevealed] = useState(false);

  return (
    <main className="welcome" data-revealed={revealed}>
      <h1 className="sr-only">RoomReset</h1>
      <Wordmark
        key={run}
        onSettled={() => setRevealed(true)}
        onReplay={() => {
          setRevealed(false); // hide the text and buttons again; they fade back in once the letters land
          setRun((r) => r + 1);
        }}
      />

      {/* Hidden until the letters are home, so the moving letters have the space to themselves. */}
      <p className="welcome-after welcome-tagline" style={{ "--i": 0 }}>
        {t("welcome.taglineBefore")}
        <br />
        {t("welcome.taglineAfter")}
      </p>
      <p className="welcome-after welcome-credits" style={{ "--i": 1 }}>
        {t("footer.credits")}
      </p>
      <div className="welcome-after welcome-actions" style={{ "--i": 2 }}>
        <Link to="/scan" className="button">
          {t("common.startScan")}
        </Link>
        <Link to="/scans" state={{ examples: true }} className="button secondary">
          {t("welcome.exploreRooms")}
        </Link>
      </div>
    </main>
  );
}

// Keys that are only held down as part of a shortcut; pressing one alone does not skip.
const MODIFIERS = new Set(["Shift", "Control", "Alt", "Meta", "AltGraph", "CapsLock", "Fn"]);

// The big animated "ROOMRESET". Purely decorative (the real heading is the sr-only <h1>),
// so it is hidden from screen readers. While it plays, any key press or click anywhere
// skips straight to the end; once it has settled, clicking it plays it again.
function Wordmark({ onSettled, onReplay }) {
  const t = useT();
  const ref = useRef(null);
  const skipClick = useRef(null); // the click that skipped, so it does not also replay
  const [phase, setPhase] = useState(() => (reducedMotion() ? "settled" : "moved"));
  const [skipped, setSkipped] = useState(false);
  const [arrows, setArrows] = useState([]);

  // Step through the phases. Any key press or click cancels what is left and jumps to "settled".
  useEffect(() => {
    if (reducedMotion()) {
      onSettled();
      return;
    }
    const timers = TIMELINE.map(([name, at]) =>
      setTimeout(() => {
        setPhase(name);
        if (name === "settled") {
          stopListening();
          onSettled();
        }
      }, at)
    );
    // A "pop" as each moved letter clicks into place: the slide home starts at "home",
    // takes 900ms (Welcome.css) and each letter starts 70ms after the previous one.
    const home = TIMELINE.find(([name]) => name === "home")[1];
    Object.keys(MOVED).forEach((_, order) => {
      timers.push(setTimeout(() => playPop(1 + order * 0.12), home + 900 + order * 70));
    });

    function skip(e) {
      if (e.type === "keydown" && MODIFIERS.has(e.key)) return;
      if (e.type === "click") skipClick.current = e;
      timers.forEach(clearTimeout);
      stopListening();
      setSkipped(true); // letters snap home instead of sliding (Welcome.css)
      setPhase("settled");
      onSettled();
    }
    function stopListening() {
      window.removeEventListener("keydown", skip);
      window.removeEventListener("click", skip, true);
    }
    window.addEventListener("keydown", skip);
    // Capture phase, so it runs before the wordmark's own onClick sees the same click.
    window.addEventListener("click", skip, true);

    return () => {
      timers.forEach(clearTimeout);
      stopListening();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Measure where each moved letter belongs and draw an arrow from where it is now.
  // Done again whenever the wordmark changes size (window resize, font loaded).
  useLayoutEffect(() => {
    const el = ref.current;
    function measure() {
      const box = el.getBoundingClientRect();
      const em = parseFloat(getComputedStyle(el).fontSize);
      const slots = el.querySelectorAll(".wm-slot");
      setArrows(
        Object.entries(MOVED).map(([i, m]) => {
          const r = slots[i].getBoundingClientRect();
          // coordinates inside the (padded) arrow layer
          const home = {
            x: r.left - box.left + r.width / 2 + PAD * em,
            y: r.top - box.top + r.height / 2 + PAD * em,
          };
          const start = { x: home.x + m.dx * em, y: home.y + m.dy * em };
          return arrowPath(start, home, em, r.width / 2);
        })
      );
    }
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    document.fonts?.ready.then(measure);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      className="wm"
      data-phase={phase}
      data-skipped={skipped}
      onClick={(e) => {
        if (e.nativeEvent !== skipClick.current) onReplay();
      }}
      title={t("welcome.replay")}
      aria-hidden="true"
    >
      {[...WORD].map((letter, i) => {
        const moved = MOVED[i];
        if (!moved) {
          return (
            <span key={i} className="wm-slot">
              {letter}
            </span>
          );
        }
        // A moved letter: an outline stays at its home spot, the real letter starts displaced.
        const order = Object.keys(MOVED).indexOf(String(i));
        return (
          <span key={i} className="wm-slot">
            <span className="wm-ghost">{letter}</span>
            <span
              className="wm-letter"
              style={{
                "--dx": `${moved.dx}em`,
                "--dy": `${moved.dy}em`,
                "--rot": `${moved.rot}deg`,
                "--delay": `${order * 70}ms`,
              }}
            >
              {letter}
            </span>
          </span>
        );
      })}

      <svg className="wm-arrows" style={{ "--pad": `${PAD}em` }}>
        {arrows.map((a, i) => (
          <g key={i} style={{ "--delay": `${i * 120}ms`, strokeWidth: `${a.width}px` }}>
            <path className="wm-arrow-line" d={a.line} pathLength="1" />
            <path className="wm-arrow-head" d={a.head} />
          </g>
        ))}
      </svg>
    </div>
  );
}

// A slightly curved arrow from `from` to `to`, starting and ending just outside the letters.
// A letter is treated as an ellipse: `halfWidth` wide, about 0.36em high (half a capital).
function arrowPath(from, to, em, halfWidth) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const len = Math.hypot(dx, dy);
  const ux = dx / len;
  const uy = dy / len;

  // distance from a letter's centre to its edge in this direction, plus a small gap
  const a = halfWidth;
  const b = 0.36 * em;
  const edge = 1 / Math.hypot(ux / a, uy / b) + 0.06 * em;

  const s = { x: from.x + ux * edge, y: from.y + uy * edge };
  const e = { x: to.x - ux * edge, y: to.y - uy * edge };
  const inner = Math.hypot(e.x - s.x, e.y - s.y);
  // control point pushed sideways, so the line bends a little like a hand-drawn arrow. It bends
  // to the side the letter was moved to (left of its home: to the left), so every arrow bows
  // away from its home spot's neighbours and none looks as if it pointed at the letter next door.
  const side = from.x < to.x ? -1 : 1;
  const bend = -uy * side >= 0 ? 0.2 : -0.2;
  const c = { x: (s.x + e.x) / 2 - uy * bend * inner, y: (s.y + e.y) / 2 + ux * bend * inner };

  // arrowhead follows the direction the curve arrives in
  const tl = Math.hypot(e.x - c.x, e.y - c.y);
  const tx = (e.x - c.x) / tl;
  const ty = (e.y - c.y) / tl;
  const h = 0.14 * em;
  const p1 = { x: e.x - tx * h - ty * h * 0.7, y: e.y - ty * h + tx * h * 0.7 };
  const p2 = { x: e.x - tx * h + ty * h * 0.7, y: e.y - ty * h - tx * h * 0.7 };

  const f = (n) => n.toFixed(1);
  return {
    width: Math.max(2, 0.02 * em).toFixed(1), // line thickness grows with the word
    line: `M${f(s.x)} ${f(s.y)} Q${f(c.x)} ${f(c.y)} ${f(e.x)} ${f(e.y)}`,
    head: `M${f(p1.x)} ${f(p1.y)} L${f(e.x)} ${f(e.y)} L${f(p2.x)} ${f(p2.y)}`,
  };
}
