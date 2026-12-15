import { useEffect, useRef, useState } from "react";
import { useT } from "../../i18n";
import { liteMode, reducedMotion } from "../../utils/motion";

const HEIGHT = 56; // px: how tall a thumbnail is (.photo-thumb in ScanViewer.css)
const AROUND = 20; // pictures are only loaded for this many thumbnails either side of the middle

// A row of small pictures of all the scan's photos, under the open photo: scroll it sideways and
// click one to jump there. The open photo's thumbnail is marked and brought to the middle.
//
//   cameras  the scan's photos: [{ url, width, height }]
//   index    which one is open
//   onOpen   called with the index of the thumbnail that was clicked
//
// There are no small versions of the photos on the server: a thumbnail is the full photo, drawn
// small. A scan can have 900 of them, far too many to download at once. So every photo gets its
// button (an empty box with its number, cheap), but only the ones near the middle of the strip
// get a picture, and the browser loads those lazily. Scroll on, and the pictures there follow.
export default function PhotoStrip({ cameras, index, onOpen }) {
  const t = useT();
  const strip = useRef(null);
  const [middle, setMiddle] = useState(index); // the thumbnail in the middle of the strip right now
  const first = useRef(true); // the strip has just appeared: go to the open photo without sliding

  // Another photo is open: bring its thumbnail to the middle of the strip. scrollTo on the strip
  // itself, not scrollIntoView, which would also scroll the page up or down.
  useEffect(() => {
    const box = strip.current;
    const thumb = box?.children[index];
    if (!thumb) return;
    setMiddle(index);
    const left = thumb.offsetLeft - (box.clientWidth - thumb.offsetWidth) / 2;
    // Slide there for a step or two; a jump far away (or "less motion" asked for, or lite mode)
    // goes at once.
    const near = Math.abs(left - box.scrollLeft) < 2 * box.clientWidth;
    box.scrollTo({ left, behavior: near && !first.current && !reducedMotion() && !liteMode() ? "smooth" : "auto" });
    first.current = false;
    // The arrow keys went to the next photo while a thumbnail had the focus: the focus goes along.
    if (box.contains(document.activeElement)) thumb.focus({ preventScroll: true });
  }, [index]);

  // The strip was scrolled: once it rests, find the thumbnail in its middle, so the pictures
  // around that one are loaded.
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  function onScroll() {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const box = strip.current;
      if (!box) return;
      const centre = box.scrollLeft + box.clientWidth / 2;
      const found = [...box.children].findIndex((thumb) => thumb.offsetLeft + thumb.offsetWidth >= centre);
      setMiddle(found === -1 ? cameras.length - 1 : found);
    }, 150);
  }

  return (
    <div
      className="photo-strip"
      ref={strip}
      role="group"
      aria-label={t("viewer.strip.label")}
      onScroll={onScroll}
      // Left and right go to the previous and next photo (the page's key handler in ScanViewer.jsx
      // still hears them). Without this the browser would also scroll the strip a little by
      // itself, which stops the slide to the middle half way.
      onKeyDown={(event) => (event.key === "ArrowLeft" || event.key === "ArrowRight") && event.preventDefault()}
    >
      {cameras.map((camera, i) => (
        <button
          key={i}
          type="button"
          className="photo-thumb"
          // The width follows the photo's shape and is set before the picture loads: nothing jumps.
          style={{ width: Math.round((HEIGHT * (camera.width || 4)) / (camera.height || 3)) }}
          aria-label={t("viewer.strip.photo", { number: i + 1, count: cameras.length })}
          aria-current={i === index ? "true" : undefined}
          // Tab stops at the open photo's thumbnail only, not at all of them: from there the
          // arrow keys go to the previous and next photo (ScanViewer.jsx).
          tabIndex={i === index ? 0 : -1}
          onClick={() => onOpen(i)}
        >
          <span aria-hidden="true">{i + 1}</span>
          {(Math.abs(i - middle) <= AROUND || i === index) && (
            <img src={camera.url} alt="" width={Math.round((HEIGHT * (camera.width || 4)) / (camera.height || 3))} height={HEIGHT} loading="lazy" decoding="async" draggable={false} />
          )}
        </button>
      ))}
    </div>
  );
}
