import { translate } from "../../i18n";
// Decides on the phone, for every candidate frame, whether it is worth sending, and what to tell
// the person scanning. Runs ~8 times a second on a 160 px grey copy of the camera image, plus the
// phone's motion sensors (motion.js), so the answer is instant; the server only gets kept frames.
//
// A frame is kept when it is
//   - bright enough and has texture (not a blank wall or a dark corner),
//   - sharp: at least BLUR_RATIO of the recent sharp frames' median (sharpness is only
//     comparable within one scan: scene and camera change it),
//   - taken while the phone turns slowly (fast turns blur, and leave gaps),
//   - new: turned at least MIN_TURN since the last kept frame, or the image changed by at least
//     MIN_CHANGE (walking straight changes the image without turning),
//   - and at least MIN_INTERVAL_MS after the last kept one (about 2 per second at most).
// If nothing was kept for STALE_MS, a quarter of MIN_CHANGE is enough, so a slow walk along one
// wall still gets frames; a phone held still sends nothing.

const SIDE = 160; // analysis image, longer side
const THUMB = 32; // thumbnail for "did the view change", longer side
const MIN_INTERVAL_MS = 450;
const STALE_MS = 1500;
const MIN_TURN = 6; // degrees
const MIN_CHANGE = 0.08; // mean absolute difference of the thumbnails, 0–1
const MAX_TURN_SPEED = 45; // deg/s; faster blurs and leaves gaps
const BLUR_RATIO = 0.55;
const MIN_BRIGHTNESS = 0.15; // 0–1
const MIN_TEXTURE = 12; // sharpness below this is a blank surface whatever the scan
const TURN_ONLY_DEGREES = 40; // turned this much in the last seconds without walking: hint to step

export function createFrameGate() {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const sharpRecent = [];
  let lastKept = null; // { t, thumb, R } of the last kept frame
  const recentTurns = []; // { t, degrees } kept-frame turns, for "only turning"

  return {
    /** Looks at the current camera image. Returns { keep, stats, hint } where hint is
     * { code, message, level } for the most important thing to say now (or null). `canSend`
     * false (the connection is busy) still judges the frame and gives hints, but keeps nothing. */
    check(video, motion, now = Date.now(), canSend = true) {
      const scale = SIDE / Math.max(video.videoWidth, video.videoHeight);
      canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
      canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const grey = greyscale(ctx.getImageData(0, 0, canvas.width, canvas.height));
      const stats = {
        brightness: mean(grey.data) / 255,
        sharpness: laplacianVariance(grey),
        turnSpeed: motion.rotationSpeed,
      };
      const thumb = downscale(grey, THUMB);
      const median = sharpRecent.length >= 5 ? sorted(sharpRecent)[sharpRecent.length >> 1] : null;

      let problem = null;
      if (stats.brightness < MIN_BRIGHTNESS) problem = { code: "dark", message: translate("recording.hint.dark"), level: "warn" };
      else if (motion.supported && stats.turnSpeed > MAX_TURN_SPEED) problem = { code: "too_fast", message: translate("recording.hint.tooFast"), level: "warn" };
      else if (stats.sharpness < MIN_TEXTURE) problem = { code: "blank", message: translate("recording.hint.blankLive"), level: "warn" };
      else if (median != null && stats.sharpness < BLUR_RATIO * median) problem = { code: "blurry", message: translate("recording.hint.blurry"), level: "warn" };

      if (!problem) {
        sharpRecent.push(stats.sharpness);
        if (sharpRecent.length > 30) sharpRecent.shift();
      }

      const since = lastKept ? now - lastKept.t : Infinity;
      const turned = lastKept ? motion.turnedBetween(lastKept.t, now) : null;
      const changed = lastKept ? difference(thumb, lastKept.thumb) : 1;
      stats.turned = turned;
      stats.changed = changed;
      // After STALE_MS, a smaller change is enough (a slow walk along a wall), but not none (held still).
      const isNew = !lastKept || (turned != null && turned >= MIN_TURN) || changed >= MIN_CHANGE || (since >= STALE_MS && changed >= MIN_CHANGE / 4);
      const keep = canSend && !problem && since >= MIN_INTERVAL_MS && isNew;

      if (keep) {
        if (turned != null) recentTurns.push({ t: now, degrees: turned });
        lastKept = { t: now, thumb };
      }
      while (recentTurns.length && recentTurns[0].t < now - 6000) recentTurns.shift();

      // Turning on the spot gives no depth: say so if the last seconds were all turning.
      const turnedRecently = recentTurns.reduce((s, x) => s + x.degrees, 0);
      const hint =
        problem ??
        (turnedRecently > TURN_ONLY_DEGREES && motion.walking === false
          ? { code: "turning_only", message: translate("recording.hint.turningOnly"), level: "info" }
          : null);
      return { keep, stats, hint };
    },
  };
}

export function greyscale({ data, width, height }) {
  const out = new Float32Array(width * height);
  for (let p = 0, q = 0; p < out.length; p++, q += 4) out[p] = 0.299 * data[q] + 0.587 * data[q + 1] + 0.114 * data[q + 2];
  return { data: out, width, height };
}

// Variance of the Laplacian, as the backend's frames.sharpness (but on a small image, so the
// numbers differ): low means blurry or blank.
export function laplacianVariance({ data, width, height }) {
  let sum = 0;
  let sumSq = 0;
  let n = 0;
  for (let y = 1; y < height - 1; y++) {
    for (let x = 1; x < width - 1; x++) {
      const i = y * width + x;
      const v = data[i - 1] + data[i + 1] + data[i - width] + data[i + width] - 4 * data[i];
      sum += v;
      sumSq += v * v;
      n++;
    }
  }
  const m = sum / n;
  return sumSq / n - m * m;
}

export function downscale({ data, width, height }, side) {
  const s = side / Math.max(width, height);
  const w = Math.max(1, Math.round(width * s));
  const h = Math.max(1, Math.round(height * s));
  const out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let total = 0;
      let count = 0;
      for (let yy = Math.floor(y / s); yy < Math.min(height, Math.floor((y + 1) / s)); yy++) {
        for (let xx = Math.floor(x / s); xx < Math.min(width, Math.floor((x + 1) / s)); xx++) {
          total += data[yy * width + xx];
          count++;
        }
      }
      out[y * w + x] = count ? total / count : 0;
    }
  }
  // normalise brightness, so a change of exposure alone does not count as a new view
  const m = mean(out) || 1;
  for (let i = 0; i < out.length; i++) out[i] /= m;
  return out;
}

export function difference(a, b) {
  if (a.length !== b.length) return 1;
  let total = 0;
  for (let i = 0; i < a.length; i++) total += Math.abs(a[i] - b[i]);
  return Math.min(1, total / a.length / 2);
}

function mean(values) {
  let total = 0;
  for (let i = 0; i < values.length; i++) total += values[i];
  return total / values.length;
}

function sorted(values) {
  return [...values].sort((a, b) => a - b);
}
