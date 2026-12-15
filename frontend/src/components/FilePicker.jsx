import { useId, useState } from "react";
import { useT } from "../i18n";

function formatSize(bytes) {
  const mb = bytes / 1_000_000;
  return mb >= 1000 ? `${(mb / 1000).toFixed(1)} GB` : `${mb.toFixed(1)} MB`;
}

function formatDuration(seconds) {
  const s = Math.round(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// A box you can click or drop a video file onto.
// `file` is the chosen file (or null), `onChange(file)` is called when it changes.
// `check` is what checking the video found (api/videoRules.js checkVideo):
// { video: { route, durationS, width, height, frames, warnings } } or { error }.
//
// For a screen reader (WCAG 4.1.3, 3.3.1): the field is named by its label only; the chosen file,
// the check's result and its warnings describe it (aria-describedby). The check's result is read
// out as it comes (a polite live region); a video that cannot be used is an error under the box,
// outside the label, read out at once (role="alert"), and marks the field invalid.
export default function FilePicker({ label, hint, file, onChange, disabled, check }) {
  const t = useT();
  const [dragging, setDragging] = useState(false);
  const id = useId();
  const ids = { label: `${id}-label`, file: `${id}-file`, hint: `${id}-hint`, status: `${id}-status`, warnings: `${id}-warnings`, error: `${id}-error` };
  const warnings = check?.video?.warnings ?? [];
  const status = !check ? t("recording.file.checking") : check.video?.frames != null ? t("recording.file.frames", { count: check.video.frames }) : "";
  const describedBy = file ? [ids.file, status && ids.status, warnings.length > 0 && ids.warnings, check?.error && ids.error] : [ids.hint];

  function handleDrop(event) {
    event.preventDefault(); // stop the browser from opening the file itself
    setDragging(false);
    if (disabled) return;
    const dropped = event.dataTransfer.files[0];
    if (dropped) onChange(dropped);
  }

  return (
    <div className="file-picker-field">
      <label
        className={`file-picker ${dragging ? "dragging" : ""} ${file ? "has-file" : ""} ${check?.error ? "invalid" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        {/* The real <input> is hidden; clicking anywhere on the <label> opens it. */}
        <input
          type="file"
          accept="video/*"
          disabled={disabled}
          aria-labelledby={ids.label}
          aria-describedby={describedBy.filter(Boolean).join(" ")}
          aria-invalid={check?.error ? true : undefined}
          onChange={(event) => onChange(event.target.files[0] ?? null)}
        />
        <span className="file-picker-label" id={ids.label}>
          {label}
        </span>
        {file ? (
          <>
            <span className="file-picker-file" id={ids.file}>
              {file.name} · {formatSize(file.size)}
              {check?.video?.durationS != null && ` · ${formatDuration(check.video.durationS)}, ${Math.min(check.video.width, check.video.height)}p`}
            </span>
            {/* the same element from "Checking…" to its result, so the change is read out */}
            <span className="file-picker-hint" id={ids.status} aria-live="polite">
              {status}
            </span>
            {warnings.length > 0 && (
              <span className="file-picker-warnings" id={ids.warnings}>
                {warnings.map((warning) => (
                  <span key={warning} className="file-picker-warning">
                    {warning}
                  </span>
                ))}
              </span>
            )}
          </>
        ) : (
          <span className="file-picker-hint" id={ids.hint}>
            {hint}
          </span>
        )}
      </label>
      {/* always there (empty when the video is fine), so what comes into it is read out */}
      <p className="file-picker-error" id={ids.error} role="alert">
        {check?.error ?? ""}
      </p>
    </div>
  );
}
