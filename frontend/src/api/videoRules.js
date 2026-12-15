// What a video needs, and how it is checked and split. The rules come from the backend
// (GET /api/scans/video-requirements, backend/reconstruction/video.py VideoRules), so the Upload page
// lists and checks exactly what the server enforces.
//
// Gates are as wide as reconstruction allows: a video is refused only when it cannot work (too
// short, too long, too small, too large to upload whole). Everything else is a warning. A video
// this browser cannot play is not refused: it goes up whole and the server reads it ("server" route).
import { FRAME_SPLIT } from "./config";
import { get } from "./http";
import { translate } from "../i18n";

let rulesPromise = null;
let rules = null;
export function getVideoRules() {
  rulesPromise ??= get("/api/scans/video-requirements").then(
    (answer) => (rules = answer),
    (err) => {
      rulesPromise = null; // try again next time
      throw err;
    }
  );
  return rulesPromise;
}

// The rules if they are already here, else null: a page opened again (New scan's Upload, each time
// it is chosen) starts with them, instead of saying "loading" for a frame.
export const videoRulesNow = () => rules;

// How many stretches a video of `duration` seconds is cut into, at most one frame each: 3 per
// second, denser (up to 10 per second) for short videos, at most 900. The same as video.py frame_count.
export function frameCount(duration, rules) {
  let rate = rules.frames_per_second;
  if (duration * rate < rules.short_video_frames) rate = Math.min(rules.max_frames_per_second, rules.short_video_frames / Math.max(duration, 1e-6));
  return Math.max(1, Math.min(rules.max_frames, Math.round(duration * rate)));
}

const minutes = (s) => (s >= 60 ? `${+(s / 60).toFixed(1)} min` : `${s} s`);
const gb = (bytes) => `${(bytes / 1e9).toFixed(1)} GB`;

// The requirements as lines for the page: [{ label, text }].
export function requirementLines(rules) {
  return [
    {
      label: translate("newscan.rules.length"),
      text: translate("newscan.rules.lengthText", {
        min: minutes(rules.min_seconds),
        max: minutes(rules.max_seconds),
        recMin: minutes(rules.recommended_min_seconds),
        recMax: minutes(rules.recommended_max_seconds),
      }),
    },
    { label: translate("newscan.rules.resolution"), text: translate("newscan.rules.resolutionText", { min: rules.min_short_side, rec: rules.recommended_short_side }) },
    {
      label: translate("newscan.rules.format"),
      text: translate("newscan.rules.formatText", { size: gb(rules.max_upload_bytes) }),
    },
    {
      label: translate("newscan.rules.used"),
      text: translate("newscan.rules.usedText"),
    },
    { label: translate("newscan.rules.filming"), text: translate("newscan.rules.filmingText") },
  ];
}

const cannotPlay = () => translate("newscan.check.cannotPlay");

// Checks a picked video in the browser. Resolves to { route, durationS, width, height, frames, warnings }:
// route "browser" (this page splits it into frames) or "server" (the video goes up whole).
// Rejects with an Error whose message says why the video cannot work.
export function checkVideo(file, rules) {
  const viaServer = (reason) => {
    if (file.size > rules.max_upload_bytes) {
      throw new Error(translate("newscan.check.tooBig", { size: gb(file.size), max: gb(rules.max_upload_bytes) }));
    }
    return { route: "server", durationS: null, width: null, height: null, frames: null, warnings: reason ? [reason] : [] };
  };
  return new Promise((resolve, reject) => {
    const video = document.createElement("video");
    const url = URL.createObjectURL(file);
    const settle = (make) => {
      URL.revokeObjectURL(url);
      try {
        resolve(make());
      } catch (err) {
        reject(err);
      }
    };
    video.preload = "metadata";
    video.muted = true;
    video.onloadedmetadata = () =>
      settle(() => {
        const { duration, videoWidth: width, videoHeight: height } = video;
        // No picture size or no length (often WebM from phones): the server can still read it.
        if (!width || !height || !Number.isFinite(duration)) return viaServer(cannotPlay());
        const short = Math.min(width, height);
        if (short < rules.min_short_side) throw new Error(translate("newscan.check.tooSmall", { width, height, min: rules.min_short_side }));
        if (duration < rules.min_seconds) throw new Error(translate("newscan.check.tooShort", { duration: duration.toFixed(1), min: rules.min_seconds }));
        if (duration > rules.max_seconds) throw new Error(translate("newscan.check.tooLong", { duration: minutes(Math.round(duration)), max: minutes(rules.max_seconds) }));
        const warnings = [];
        if (duration < rules.recommended_min_seconds) warnings.push(translate("newscan.check.warnShort", { duration: Math.round(duration) }));
        if (duration > rules.recommended_max_seconds) warnings.push(translate("newscan.check.warnLong", { duration: minutes(Math.round(duration)) }));
        if (short < rules.recommended_short_side) warnings.push(translate("newscan.check.warnLowRes", { short }));
        if (FRAME_SPLIT === "server") return { ...viaServer(null), durationS: duration, width, height, warnings };
        return { route: "browser", durationS: duration, width, height, frames: frameCount(duration, rules), warnings };
      });
    video.onerror = () => settle(() => viaServer(cannotPlay()));
    video.src = url;
  });
}
