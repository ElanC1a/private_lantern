import { useEffect, useId, useMemo, useRef, useState } from "react";
import { encode } from "uqr";
import { useT } from "../i18n";
import { usePresence } from "../utils/motion";

// "Share" on a scan's page: a small panel with a QR code of the page's address, the address itself,
// "Copy link" and, where the phone has one, its own share sheet (navigator.share).
// For the person who checked the room to pass the result on: whoever opens the link sees the same
// scan or comparison (its address is the key to it, see the README), under the server's name for
// it, as names live in each browser's My scans.
// Only for a finished result: a comparison still waiting has an address only this browser knows.
export default function ShareScan({ scan }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const panelId = useId();
  const box = useRef(null);
  const button = useRef(null);
  const panel = useRef(null);
  const { mounted, leaving } = usePresence(open, panel);
  const url = `${location.origin}/scans/${encodeURIComponent(scan.id)}`;
  const qr = useMemo(() => encode(url, { ecc: "M", border: 2 }), [url]);

  // Escape or a press outside closes it (and the focus leaving it, below); Escape puts the focus
  // back on the button.
  useEffect(() => {
    if (!open) return;
    const outside = (event) => !box.current?.contains(event.target) && setOpen(false);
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

  // "Copied" shows for 2 s, then the button says "Copy link" again.
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  if (scan.status !== "ready") return null;

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      // no clipboard (http, an old browser, permission refused): select the address to copy by hand
      panel.current?.querySelector("input")?.select();
    }
  }

  const canShare = typeof navigator.share === "function";

  return (
    // Tabbing on past the panel closes it: left open, it would cover the controls the focus moves
    // to under it (WCAG 2.4.11; on a phone it lies over the view's tabs and buttons). Only a focus
    // that lands outside: a click on the panel's text (no new focus) keeps it open.
    <div className="download-menu share-scan" ref={box} onBlur={(event) => event.relatedTarget && !box.current?.contains(event.relatedTarget) && setOpen(false)}>
      <button
        type="button"
        ref={button}
        className="button secondary small share-button"
        aria-expanded={open}
        aria-controls={mounted ? panelId : undefined}
        onClick={() => setOpen((o) => !o)}
      >
        <ShareIcon />
        {t("share.button")}
      </button>
      {mounted && (
        <div
          ref={panel}
          id={panelId}
          className="download-popover share-panel"
          data-leaving={leaving ? "" : undefined}
          inert={leaving}
          aria-hidden={leaving || undefined}
          role="group"
          aria-label={t("share.title")}
        >
          <p className="share-title">{t("share.title")}</p>
          <svg
            className="share-qr"
            viewBox={`0 0 ${qr.size} ${qr.size}`}
            shapeRendering="crispEdges"
            role="img"
            aria-label={t("share.qrLabel")}
          >
            <rect width={qr.size} height={qr.size} fill="#fff" />
            <path fill="#000" d={qrPath(qr.data)} />
          </svg>
          <p className="share-hint muted">{t("share.hint")}</p>
          <label className="share-url">
            <span className="sr-only">{t("share.address")}</span>
            <input type="text" readOnly value={url} onFocus={(event) => event.target.select()} />
          </label>
          <div className="share-actions">
            <button type="button" className="button small" onClick={copy}>
              {copied ? t("share.copied") : t("share.copy")}
            </button>
            {canShare && (
              <button type="button" className="button secondary small" onClick={() => navigator.share({ title: scan.name, url }).catch(() => {})}>
                {t("share.native")}
              </button>
            )}
          </div>
          <p className="sr-only" role="status">
            {copied ? t("share.copied") : ""}
          </p>
        </div>
      )}
    </div>
  );
}

// One square per dark module, joined into a single path (small, and sharp at any size).
function qrPath(rows) {
  let d = "";
  rows.forEach((row, y) => row.forEach((dark, x) => dark && (d += `M${x} ${y}h1v1h-1z`)));
  return d;
}

// Drawn like the header's other icons: an arrow leaving a box.
function ShareIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3v12M7.5 7.5 12 3l4.5 4.5" />
      <path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7" />
    </svg>
  );
}
