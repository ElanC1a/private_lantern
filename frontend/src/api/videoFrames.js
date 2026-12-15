// Splits a video into frames in the browser, so a recording can be uploaded as frames: many small
// requests pass any proxy's body limit, and nothing large has to go up at once. Videos this
// browser cannot play go up whole instead (library.js, route "server"); the server picks frames
// the same way (backend/reconstruction/video.py, whose docstring has the details and numbers).
//
// Frames are picked like the Live mode's gate (components/live/frameGate.js, whose measurements
// this uses), with looser thresholds as nobody was guided while filming: the video is cut into
// stretches (videoRules.js frameCount: 3 a second, up to 10 in short videos, at most 900); in each,
// a few candidates are looked at on a 160 px grey copy, the sharpest bright, textured one is the
// stretch's best, and the gate keeps it if it is not blurred next to the recent ones and shows a
// new view. The video is played fast to get there (see byPlaying).
import { difference, downscale, greyscale, laplacianVariance } from "../components/live/frameGate";
import { frameCount } from "./videoRules";
import { translate } from "../i18n";

const JPEG_QUALITY = 0.9;
const FIRST_FRAME_TIMEOUT_MS = 15000; // no frame by then: this browser cannot decode the video

// The gate's view of one frame (video.py look).
function look(grey) {
  let sum = 0;
  for (let i = 0; i < grey.data.length; i++) sum += grey.data[i];
  return { brightness: sum / grey.data.length / 255, sharpness: laplacianVariance(grey), thumb: downscale(grey, 32) };
}

// Keeps a stretch's best frame or not (video.py Gate).
function createGate(rules) {
  const recent = [];
  let last = null; // { stretch, thumb }
  return (stretch, seen) => {
    const median = recent.length >= 5 ? [...recent].sort((a, b) => a - b)[recent.length >> 1] : null;
    recent.push(seen.sharpness);
    if (recent.length > rules.blur_history) recent.shift();
    if (median != null && seen.sharpness < rules.blur_ratio * median) return false;
    if (last) {
      const changed = difference(seen.thumb, last.thumb);
      const stale = stretch - last.stretch >= rules.stale_stretches;
      if (changed < rules.min_change && !(stale && changed >= rules.stale_change)) return false;
    }
    last = { stretch, thumb: seen.thumb };
    return true;
  };
}

// The times looked at: per stretch at least 2, about candidates_per_second (video.py candidates).
function candidateTimes(duration, count, rules) {
  const times = [];
  const length = duration / count;
  const per = Math.max(2, Math.round(rules.candidates_per_second * length));
  for (let stretch = 0; stretch < count; stretch++) {
    for (let k = 0; k < per; k++) times.push({ t: Math.min(duration - 0.001, (stretch + (k + 0.5) / per) * length), stretch });
  }
  return times;
}

// Calls onFrame(blob, index, stretches) for every kept frame, in order, and waits for it (so
// uploads can hold the split back). onProgress(stretches done, stretches) as it goes. Rejects if
// the browser cannot decode the video; `error.noFrames` is set when it failed before handing on
// any frame (then the video can still go up whole), `error.unusable` when every frame was dark,
// blank or blurred.
export async function splitVideo(file, rules, { onFrame, onProgress }) {
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  video.src = url;
  try {
    // Metadata, not "loadeddata": iPhone Safari loads no frame until asked for one (a seek does that).
    const loaded = once(video, "loadedmetadata");
    video.load();
    try {
      await loaded;
    } catch (err) {
      err.noFrames = true;
      throw err;
    }
    const { duration, videoWidth: w, videoHeight: h } = video;
    const count = frameCount(duration, rules);
    const scale = Math.min(1, rules.max_image_size / Math.max(w, h));
    const best = document.createElement("canvas"); // the stretch's best candidate, full size
    best.width = Math.round(w * scale);
    best.height = Math.round(h * scale);
    const bestCtx = best.getContext("2d");
    const probe = document.createElement("canvas"); // 160 px copy the gate looks at
    probe.width = Math.max(1, Math.round((160 * w) / Math.max(w, h)));
    probe.height = Math.max(1, Math.round((160 * h) / Math.max(w, h)));
    const probeCtx = probe.getContext("2d", { willReadFrequently: true });
    const keep = createGate(rules);
    let handed = 0;
    let bestSeen = null;

    const times = candidateTimes(duration, count, rules);
    const grab = async (i) => {
      const { stretch } = times[i];
      probeCtx.drawImage(video, 0, 0, probe.width, probe.height);
      const seen = look(greyscale(probeCtx.getImageData(0, 0, probe.width, probe.height)));
      const usable = seen.brightness >= rules.min_brightness && seen.sharpness >= rules.min_texture;
      if (usable && (!bestSeen || seen.sharpness > bestSeen.sharpness)) {
        bestCtx.drawImage(video, 0, 0, best.width, best.height);
        bestSeen = seen;
      }
      if (i + 1 < times.length && times[i + 1].stretch === stretch) return;
      if (bestSeen && keep(stretch, bestSeen)) {
        const blob = await new Promise((resolve) => best.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
        await onFrame(blob, handed++, count);
      }
      bestSeen = null;
      onProgress?.(stretch + 1, count);
    };
    try {
      if ("requestVideoFrameCallback" in video) await byPlaying(video, times.map((c) => c.t), grab);
      else for (let i = 0; i < times.length; i++) await seek(video, times[i].t).then(() => grab(i));
    } catch (err) {
      err.noFrames = handed === 0;
      throw err;
    }
    if (handed === 0) throw Object.assign(new Error(translate("recording.video.noUsable")), { noFrames: true, unusable: true });
    return { total: handed, stretches: count, durationS: duration, width: w, height: h };
  } finally {
    URL.revokeObjectURL(url);
    video.removeAttribute("src");
    video.load();
  }
}

// Plays the video (muted, fast) and grabs the first frame shown at or after each time. Decoding
// in order is much faster than seeking, which decodes from the last keyframe every time (up to
// several seconds of video). Pauses while a frame is handed on, so slow uploads hold it back.
const PLAYBACK_RATE = 4;

function byPlaying(video, times, grab) {
  return new Promise((resolve, reject) => {
    let next = 0;
    let busy = false;
    let shown = false;
    const watchdog = setTimeout(() => {
      if (!shown) {
        video.pause();
        reject(new Error(translate("recording.video.noPicture")));
      }
    }, FIRST_FRAME_TIMEOUT_MS);
    const take = async (mediaTime) => {
      video.pause();
      while (next < times.length && (mediaTime >= times[next] || video.ended)) await grab(next++);
    };
    const onFrame = async (_, { mediaTime }) => {
      shown = true;
      clearTimeout(watchdog);
      try {
        if (mediaTime >= times[next]) {
          busy = true;
          await take(mediaTime);
          busy = false;
          if (next >= times.length) return resolve();
          await video.play();
        }
        video.requestVideoFrameCallback(onFrame);
      } catch (err) {
        reject(err);
      }
    };
    // The last frame can come before the last target time: no frame callback follows the end.
    video.addEventListener(
      "ended",
      async () => {
        if (busy) return; // onFrame is grabbing; it resolves
        try {
          await take(Infinity);
          resolve();
        } catch (err) {
          reject(err);
        }
      },
      { once: true },
    );
    video.addEventListener("error", () => reject(new Error(translate("recording.video.stopped"))), { once: true });
    video.requestVideoFrameCallback(onFrame);
    video.playbackRate = PLAYBACK_RATE;
    video.play().catch(reject);
  });
}

function seek(video, time) {
  const done = once(video, "seeked");
  video.currentTime = time;
  return done;
}

// Resolves on `event`, rejects if the video fails first; removes both listeners either way.
function once(video, event) {
  return new Promise((resolve, reject) => {
    const done = () => {
      video.removeEventListener(event, onEvent);
      video.removeEventListener("error", onError);
    };
    const onEvent = () => {
      done();
      resolve();
    };
    const onError = () => {
      done();
      reject(new Error(translate("recording.video.cannotRead")));
    };
    video.addEventListener(event, onEvent);
    video.addEventListener("error", onError);
  });
}

