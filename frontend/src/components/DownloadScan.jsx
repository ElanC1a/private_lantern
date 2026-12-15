import { useEffect, useId, useRef, useState } from "react";
import { dayOf, scanBundleUrl, scanZips } from "../api/scans";
import { usePresence } from "../utils/motion";
import { DownloadArrowIcon } from "./Icons";
import { useT } from "../i18n";

// Downloading a 3D model: a small icon in the corner of a result panel, or (`wordy`, on the scan's
// page) a button that says "Download 3D model". What downloads is the scan as the server keeps it,
// every file in one zip, straight into the browser's downloads (a plain link: the server sends it
// as an attachment, so nothing is held in this page, however big it is). A comparison has two
// scans: the icon opens a little menu with one zip each.

const HINT = "recording.download.hint";
// The same, short, written under the wordy button (the scan's page), so it is seen before
// downloading, not only in a tooltip.
const SHORT_HINT = "recording.download.shortHint";

// On a scan's page (ScanViewer): one scan, or a comparison's before and after.
export default function DownloadScan({ scan }) {
  const t = useT();
  const files = scanZips(scan).map((zip) => ({ ...zip, label: t(LABELS[zip.which]) }));
  return <DownloadIcon files={files} wordy />;
}

const LABELS = { scan: "recording.download.scan", before: "recording.download.before", after: "recording.download.after" };

// Starts the download of each of `files` ([{ id, name }]), one after the other, as the links
// above do (the server sends each zip as an attachment, so nothing is held in this page): a link
// clicked for each, `gapMs` apart, as browsers refuse many downloads started at once. Resolves
// once the last one is started. `only`: start only the first that many (iOS Safari starts one).
export async function startDownloads(files, { gapMs = 800, only = files.length } = {}) {
  for (const [i, f] of files.slice(0, only).entries()) {
    if (i > 0) await new Promise((resolve) => setTimeout(resolve, gapMs));
    const a = document.createElement("a");
    a.href = scanBundleUrl(f.id, f.name);
    a.download = "";
    a.hidden = true;
    // Only the download: the page's own click handlers (My scans ends the choosing on a click
    // outside its cards and bar) never hear of it.
    a.addEventListener("click", (event) => event.stopPropagation());
    document.body.append(a);
    a.click();
    a.remove();
  }
}

// iPhone and iPad (an iPad says it is a Mac, but has touch): Safari there starts only the first of
// several downloads a page starts by itself; each further one needs a tap of its own.
export const startsOneDownload = () =>
  typeof navigator !== "undefined" && (/iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1));

// `files`: [{ id, label, name }] (name: the zip's file name, without ".zip").
// `wordy`: a button with the words "Download 3D model" instead of the bare icon.
export function DownloadIcon({ files, className = "", wordy = false }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const hintId = useId();
  const box = useRef(null);
  const button = useRef(null);
  const popover = useRef(null);
  // Closing: the menu shrinks back into its button (motion.css), out of reach at once.
  const { mounted, leaving } = usePresence(open, popover);
  useEffect(() => {
    if (!open) return;
    const outside = (event) => !box.current?.contains(event.target) && setOpen(false);
    // Escape closes it; the keyboard focus goes back to the button if it was inside the list.
    const escape = (event) => {
      if (event.key !== "Escape") return;
      if (box.current?.contains(document.activeElement)) button.current?.focus();
      setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  if (!files.length) return null;
  const look = wordy ? "button secondary small download-button" : "download-icon";
  const words = wordy && t("recording.download.model");

  if (files.length === 1) {
    const [f] = files;
    const link = (
      <a className={`${look} ${wordy ? "" : className}`} href={scanBundleUrl(f.id, f.name)} download aria-label={wordy ? undefined : `${f.label} (.zip)`}
        aria-describedby={wordy ? hintId : undefined} title={wordy ? undefined : `${f.label} (.zip). ${t(HINT)}`}>
        <DownloadArrowIcon />
        {words}
      </a>
    );
    if (!wordy) return link;
    // The size, in words under the button (and read with it).
    return (
      <div className={`download-with-hint ${className}`}>
        {link}
        <p id={hintId} className="download-hint muted">
          {t(SHORT_HINT)} (.zip)
        </p>
      </div>
    );
  }
  // A button that shows a short list of links (a "disclosure"): Tab walks into it. Not an ARIA
  // menu, which would promise arrow keys and a focus that moves into it.
  return (
    <div className={`download-menu ${className}`} ref={box}>
      <button ref={button} type="button" className={look} onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={wordy ? undefined : t("recording.download.scans")} title={t("recording.download.scans")}>
        <DownloadArrowIcon />
        {words}
      </button>
      {mounted && (
        <div className="download-popover" ref={popover} data-leaving={leaving ? "" : undefined} inert={leaving} aria-hidden={leaving || undefined}>
          {files.map((f) => (
            <a key={f.id} href={scanBundleUrl(f.id, f.name)} download onClick={() => setOpen(false)}>
              {f.label} (.zip)
            </a>
          ))}
          <p className="muted">{t(HINT)}</p>
        </div>
      )}
    </div>
  );
}

export { dayOf }; // (ScanResult.jsx)
