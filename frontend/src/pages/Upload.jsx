import { useEffect, useId, useRef, useState } from "react";
import { uploadVideo } from "../api/library";
import { createScan } from "../api/live";
import { checkVideo, getVideoRules, videoRulesNow } from "../api/videoRules";
import FilePicker from "../components/FilePicker";
import UploadHelp from "../components/help/UploadHelp";
import ProgressBar from "../components/ProgressBar";
import { ResultPanel, SavedLine, SavedStatus, useAutoSave, usePollScan } from "../components/ScanResult";
import { translate, useT } from "../i18n";
import { useKeepFocus } from "../utils/focus";
import { notifyScanDone, prepareNotifications } from "../utils/sound";
import "./Upload.css";

// One video of a room becomes one scan, the same as a Live or AR recording (api/library.js): it is
// in My scans as soon as the server created it (named as typed, else "Video · <file name>"), the
// server starts on it as soon as it is uploaded, and the result panel offers to rename it or to
// compare it with an earlier scan of the same room.
//
// The page goes through these phases:
//   "form"       → user picks the video (and may name the room)
//   "uploading"  → this browser splits the video into frames and uploads them, or uploads the
//                  video whole when it cannot play it (api/videoRules.js, library.js uploadVideo)
//   "processing" → the server builds the 3D model (we poll its status, the preview grows)
//   "done"       → ok, incomplete or failed (see `scan`)
//   "failed"     → the upload went wrong (`error` has message and hint)
// Part of the New scan page (pages/Scan.jsx): the last fallback, and handy for testing.
// `onBusy(true)` while uploading or processing.
const UPLOAD_ENTRY = { mode: "Upload" };

export default function Upload({ onBusy } = {}) {
  const t = useT();
  const [name, setName] = useState("");
  const [file, setFile] = useState(null);
  const [check, setCheck] = useState(null); // what checkVideo found: { video } if usable, { error } if not

  const [phase, setPhase] = useState("form");
  const [upload, setUpload] = useState(null); // { picked, uploaded, total }
  const [scan, setScan] = useState(null); // GET /api/scans/{id} once processing
  const [kept, keep, clearKept] = useAutoSave(); // its entry in My scans, from the moment the server created it
  const [error, setError] = useState(null); // { message, hint }
  const [rules, setRules] = useState(videoRulesNow); // what a video needs, from the server (api/videoRules.js)
  const [rulesError, setRulesError] = useState(null);

  const canSubmit = Boolean(check?.video);
  // Why Upload cannot be pressed yet: said under it, and its description (aria-describedby).
  const whyId = useId();
  const why = canSubmit ? null : whyDisabled({ rules, rulesError, file, check });
  // After Upload is pressed it is gone: the keyboard focus goes to what took its place.
  const panel = useRef(null);
  useKeepFocus(panel, phase);
  const busy = phase === "uploading" || phase === "processing";
  useEffect(() => {
    onBusy?.(busy);
  }, [busy, onBusy]);
  useEffect(() => () => onBusy?.(false), [onBusy]);
  useEffect(() => {
    if (rules) return;
    getVideoRules()
      .then(setRules)
      .catch((err) => setRulesError(err));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- once, on arrival

  // Check the video as soon as it is picked, with the server's rules (length, resolution, size).
  // Only the last pick's answer counts: a large video can take longer to read than the one picked
  // after it, and its answer (its length, its frames) must not stand for the new one.
  const picking = useRef(null);
  function pick(picked) {
    picking.current = picked;
    setFile(picked);
    setCheck(null);
    if (!picked || !rules) return;
    const answer = (result) => picking.current === picked && setCheck(result);
    checkVideo(picked, rules)
      .then((video) => answer({ video }))
      .catch((err) => answer({ error: err.message }));
  }

  function fail(err) {
    setError({ message: err.message, hint: err.hint, lang: err.lang });
    setPhase("failed");
  }

  async function handleSubmit(event) {
    event.preventDefault(); // a <form> would otherwise reload the page
    prepareNotifications(); // ask now (during the click), so we may ping the user when it is done
    setError(null);
    setUpload(null);
    clearKept();
    setPhase("uploading");
    try {
      const created = await createScan();
      // In My scans at once, before the upload: closing the page now still leaves it listed.
      keep(created, { mode: "Upload", name, fileName: file.name, sizeMb: Math.round(file.size / 1_000_000), durationS: check.video.durationS ?? null });
      const video = await uploadVideo(created.id, file, check.video, rules, setUpload);
      setScan(video.scan);
      setPhase("processing");
    } catch (err) {
      fail(err);
    }
  }

  usePollScan(scan?.id, phase === "processing", {
    onScan: setScan,
    onFinished: (latest) => {
      setPhase("done");
      notifyScanDone({ ok: latest.status !== "failed" });
    },
    onError: fail,
  });

  function restart() {
    setName("");
    pick(null);
    setScan(null);
    setUpload(null);
    setPhase("form");
  }

  return (
    <div className="upload">
      {/* How to film and what a video needs are behind the "?"; what stops an upload stays here. */}
      <div className="help-row upload-intro">
        <p className="muted">{t("recording.upload.intro")}</p>
        <UploadHelp rules={rules} rulesError={rulesError} />
      </div>

      {phase === "form" && rulesError && (
        <p className="error upload-rules-error" role="alert">
          {t.parts("recording.upload.rulesError", { message: <span lang={rulesError.lang}>{rulesError.message}</span> })}
        </p>
      )}

      {(phase === "form" || phase === "uploading" || phase === "failed") && (
        <form onSubmit={handleSubmit} className="upload-form">
          <label className="field">
            <span>{t("recording.upload.roomName")}</span>
            <input
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={t("recording.upload.roomPlaceholder")}
              disabled={phase !== "form"}
            />
          </label>

          <div className="upload-pickers">
            <FilePicker
              label={t("recording.upload.video")}
              hint={rules || rulesError ? t("recording.upload.pickHint") : t("recording.upload.loadingRules")}
              file={file}
              onChange={pick}
              disabled={phase !== "form" || !rules}
              check={check}
            />
          </div>

          {phase === "form" && (
            <button type="submit" className="button" disabled={!canSubmit} aria-describedby={why ? whyId : undefined}>
              {t("recording.upload.submit")}
            </button>
          )}
          {phase === "form" && why && (
            <p className="muted upload-why" id={whyId}>
              {why}
            </p>
          )}
        </form>
      )}

      {phase === "uploading" && (
        <div className="upload-status" ref={panel} tabIndex={-1}>
          <ProgressBar label={uploadLabel(upload)} percent={uploadPercent(upload)} />
          <SavedLine kept={kept} />
        </div>
      )}

      {phase === "failed" && (
        <div className="upload-status" ref={panel} tabIndex={-1}>
          <p className="error" role="alert" lang={error?.lang}>{error?.message}</p>
          {error?.hint && <p className="muted" lang={error.lang}>{error.hint}</p>}
          <button className="button" onClick={restart}>
            {t("common.retry")}
          </button>
        </div>
      )}

      {(phase === "processing" || phase === "done") && <ResultPanel ref={panel} phase={phase} scan={scan} entry={UPLOAD_ENTRY} onScanMore={null} onRestart={restart} />}
      <SavedStatus kept={kept} />
    </div>
  );
}

// Why the form cannot be sent yet, in a few words (null: it can).
function whyDisabled({ rules, rulesError, file, check }) {
  if (rulesError) return translate("recording.upload.why.offline");
  if (!rules) return translate("recording.upload.why.loading");
  if (!file) return translate("recording.upload.why.noFile");
  if (!check) return translate("recording.upload.why.checking");
  if (check.error) return translate("recording.upload.why.unusable");
  return null;
}

function uploadLabel(state) {
  if (!state) return translate("recording.upload.progress.starting");
  if (state.whole) return translate("recording.upload.progress.whole", { uploaded: Math.round(state.uploaded / 1e6), total: Math.round(state.total / 1e6) });
  if (state.picked >= state.total && state.uploaded >= state.kept && state.total) return translate(state.kept === 1 ? "recording.upload.progress.done.one" : "recording.upload.progress.done.other", { count: state.kept });
  return translate(state.kept === 1 ? "recording.upload.progress.frames.one" : "recording.upload.progress.frames.other", { percent: Math.round((100 * state.picked) / (state.total || 1)), kept: state.kept, uploaded: state.uploaded });
}

function uploadPercent(state) {
  if (!state?.total) return 0;
  if (state.whole) return (100 * state.uploaded) / state.total;
  return ((100 * state.picked) / state.total) * (state.kept ? state.uploaded / state.kept : 1);
}
