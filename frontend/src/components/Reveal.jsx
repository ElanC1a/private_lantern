import { useRef } from "react";
import { usePresence } from "../utils/motion";

// A block that unfolds when `show` turns true and folds away when it turns false (motion.css
// .reveal: its height from 0 where the browser can, else a fade). While it folds away it keeps
// showing what it showed last, out of reach (inert) and hidden from screen readers; without
// animations it comes and goes at once, as a plain `show && children` would.
export default function Reveal({ show, children }) {
  const box = useRef(null);
  const { mounted, leaving } = usePresence(show, box);
  const last = useRef(children);
  if (show) last.current = children;
  if (!mounted) return null;
  return (
    <div ref={box} className="reveal" data-leaving={leaving ? "" : undefined} inert={leaving} aria-hidden={leaving || undefined}>
      <div>{show ? children : last.current}</div>
    </div>
  );
}
