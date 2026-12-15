// Everything the phone does per WebXR frame in the AR mode, in one place, timed step by step:
//
//   every frame       pose → room map path, points drawn over the camera
//   every CHECK_MS    160 px camera copy → sharpness; keyframe decision (keyframes.js)
//   every MAP_MS      (with depth) coarse depth → world points → room map (roomMap.js)
//   every GUIDE_MS    coverage and the instruction to show
//   on a keyframe     camera image at KEYFRAME_SIDE, depth at DEPTH_SIDE, lens from the
//                     projection → handed to onKeyframe (the page encodes and uploads it)
//   in between        (with depth) a depth-only frame at most every depthFrameMs (as often as
//                     the live map takes depth), while tracking is good, the phone does not
//                     move very fast (depthFrameMaxTurn, depthFrameMaxWalk: looser than for a
//                     keyframe, and no blur check, as the photo only colours the points) and
//                     it has moved or turned a little since the last frame sent: depth at
//                     depthSide with the 160 px copy the sharpness check already read as its
//                     photo (no second camera read) → onKeyframe too, with meta.depth_only and
//                     meta.between. The server fuses its depth but matches no features on it.
//                     So nearly all the depth the live map sees reaches the server, and the
//                     amber dots (seen live, not uploaded) stay few. Its own budget
//                     (maxDepthFrames), so it never crowds out keyframes (keyframes.js
//                     maxKeyframes; the server takes XrLimits.max_frames, 2000, per scan). The
//                     page may refuse one (onKeyframe returns false) when its uploads are behind.
//
// Every uploaded frame's depth also goes into the room map, with where the phone was, so the dots
// over the camera tell what the server will have (roomMap.js).
//
// No DOM here except through the frame's readCamera, so scripts/bench-xr.mjs can replay it with
// a fake frame. `timings()` says what each step cost on this phone; the page sends it to the
// server with the scan (xr/session.json), so real phones report their own costs.

import { greyscale, laplacianVariance } from "../live/frameGate.js";
import { fitLongSide, intrinsicsFor, sampleDepth, toMillimetres, unprojectDepth } from "./geometry.js";
import { createKeyframeSelector, poseOf } from "./keyframes.js";
import { createRoomMap } from "./roomMap.js";
import { translate } from "../../i18n";

// Metres: phone depth further away is left out, for the live map and the uploaded frames' points
// (the dots) alike. The same value as the server's DepthOptions.max_depth (backend/reconstruction/
// xr/depth.py), up to which it fuses depth: change both together, so the dots show what the server uses.
export const MAX_DEPTH = 6;

export const CAPTURE_DEFAULTS = {
  checkMs: 125, // about 8 keyframe decisions a second, as the Live mode
  mapMs: 200,
  guideMs: 200,
  // Sizes are the long side in pixels, the same in portrait and landscape.
  sharpnessSide: 160,
  keyframeSide: 1280, // the server stores frames at most this large
  depthSide: 160, // uploaded depth, as ARCore's own depth resolution (server limit: 320 a side)
  mapDepthSide: 40, // coarse depth for the live map
  maxDepth: MAX_DEPTH,
  edgeJump: 0.1, // uploaded frames' points: left out where the depth jumps by more than this share to a neighbouring pixel
  depthFrames: true, // the in-between depth-only frames (off: keyframes only, e.g. to compare)
  depthFrameMs: 200, // as often as the live map takes depth (mapMs); checks come every checkMs, so ~4 a second
  depthFrameQuality: 0.7, // JPEG of their photo, the sharpnessSide copy (keyframes: 0.9 at keyframeSide)
  depthFrameMaxTurn: 120, // deg/s: faster turns are left out (keyframes: maxTurnSpeed)...
  depthFrameMaxWalk: 1.5, // ...as are faster walks, m/s (keyframes: maxWalkSpeed)
  depthFrameMove: 0.04, // metres moved or...
  depthFrameTurn: 2, // ...degrees turned since the last frame sent; less is the same view again
  maxDepthFrames: 1200, // 5 minutes at 4 a second; with maxKeyframes (800) under the server's 2000 frames per scan (it fuses at most 600, evenly: XrOptions.max_depth_frames)
};

const KEYFRAME_QUALITY = 0.9;
const SERVER_MIN_DEPTH_ONLY_SIDE = 64; // XrLimits.min_depth_only_side: a smaller depth-only photo is rejected (frame_too_small)

export function createCapture({ onKeyframe, options = {}, selector = createKeyframeSelector(), map = createRoomMap() }) {
  const o = { ...CAPTURE_DEFAULTS, ...options };
  const steps = {};
  const turnCos = Math.cos((o.depthFrameTurn * Math.PI) / 180);
  let lastCheck = -Infinity;
  let lastMap = -Infinity;
  let lastGuide = -Infinity;
  let lastSent = null; // { t, position, forward } of the last keyframe or depth-only frame
  let checked = 0;
  let kept = 0;
  let depthFrames = 0;
  let problem = null; // from the keyframe check: tracking, speed, blur (updated every checkMs)
  let guidance = null; // from the room map (updated every guideMs)
  let pose = null;

  function timed(name, fn) {
    const t0 = performance.now();
    const result = fn();
    record(name, performance.now() - t0);
    return result;
  }

  function record(name, ms) {
    const s = (steps[name] ??= { count: 0, total: 0, max: 0 });
    s.count++;
    s.total += ms;
    s.max = Math.max(s.max, ms);
  }

  // The camera image at `side` (or `image`, already read) and, with depth, the depth at depthSide
  // (millimetres, for the upload) and every 4th of its pixels as world points, without the depth
  // edges (for the map).
  function read(f, side, image = f.readCamera(side)) {
    if (!image) return null;
    let depth = null;
    let points = null;
    if (f.depth) {
      const [w, h] = fitLongSide(o.depthSide, image.width, image.height);
      const metres = sampleDepth(f.depth, w, h);
      depth = { data: toMillimetres(metres), width: w, height: h };
      points = unprojectDepth(metres, w, h, f.matrix, f.projection, 4, o.maxDepth, o.edgeJump);
    }
    return { image, depth, points };
  }

  // depthOnly: kept for its depth, not its features (a blank-wall keyframe or a frame between
  // keyframes); between: one of the frames between keyframes, so the server can leave those out
  // alone (XrOptions.use_depth_frames) and keep the blank-wall keyframes.
  function metaFor(f, frame, sharpness, depthOnly, between = false) {
    return {
      pose: Array.from(f.matrix),
      projection: Array.from(f.projection),
      intrinsics: intrinsicsFor(f.projection, frame.image.width, frame.image.height),
      time: f.time,
      tracking: f.tracking,
      ...(sharpness != null && { sharpness: Math.round(sharpness * 100) / 100 }),
      ...(frame.depth && { depth_size: [frame.depth.width, frame.depth.height], depth_scale: 0.001 }),
      ...(depthOnly && { depth_only: true }),
      ...(between && { between: true }),
    };
  }

  // A depth-only frame between keyframes: not when tracking is lost or the phone moves very fast,
  // nor when the last frame sent was moments ago or from about the same spot looking the same way
  // (standing still sends nothing). Blur does not matter: its photo only colours the points.
  function wantDepthFrame(f, decision) {
    if (!o.depthFrames || !f.depth || !f.tracking || depthFrames >= o.maxDepthFrames) return false;
    if (decision.stats.turnSpeed > o.depthFrameMaxTurn || decision.stats.walkSpeed > o.depthFrameMaxWalk) return false;
    if (!lastSent) return true;
    if (f.time - lastSent.t < o.depthFrameMs) return false;
    const moved = Math.hypot(...pose.position.map((v, i) => v - lastSent.position[i]));
    const cos = pose.forward[0] * lastSent.forward[0] + pose.forward[1] * lastSent.forward[1] + pose.forward[2] * lastSent.forward[2];
    return moved >= o.depthFrameMove || cos < turnCos;
  }

  // small: the camera copy the sharpness check read (sharpnessSide), the frame's photo.
  function depthFrame(f, sharpness, small) {
    const frame = timed("depth_frame_read", () => {
      const out = small ? read(f, o.sharpnessSide, small) : null;
      return out?.depth && Math.min(out.image.width, out.image.height) >= SERVER_MIN_DEPTH_ONLY_SIDE ? out : null;
    });
    if (!frame) return;
    const accepted = onKeyframe({ image: frame.image, depth: frame.depth, quality: o.depthFrameQuality, depthFrame: true, meta: metaFor(f, frame, sharpness, true, true) });
    if (accepted === false) return; // the page's uploads are behind: these are extras
    depthFrames++;
    lastSent = { t: f.time, ...pose };
    timed("map_depth_frame", () => map.addPoints(frame.points, pose.position));
  }

  return {
    map,
    record,
    /** One WebXR frame (see xrSession.js). Returns the latest instruction. */
    frame(f) {
      if (!f.matrix) return { code: "tracking", message: translate("recording.hint.tracking"), level: "warn" };
      pose = poseOf(f.matrix);
      timed("pose", () => map.addPose(pose.position));
      if (f.planes) timed("planes", () => map.setPlanes(f.planes));

      if (f.depth && f.time - lastMap >= o.mapMs) {
        lastMap = f.time;
        timed("depth_map", () => {
          const [w, h] = fitLongSide(o.mapDepthSide, f.viewport.width, f.viewport.height);
          const depth = sampleDepth(f.depth, w, h);
          map.addPoints(unprojectDepth(depth, w, h, f.matrix, f.projection, 1, o.maxDepth));
        });
      }

      if (f.time - lastCheck >= o.checkMs) {
        lastCheck = f.time;
        checked++;
        let small = null; // also the photo of a depth-only frame
        const sharpness = timed("sharpness", () => {
          small = f.readCamera(o.sharpnessSide);
          return small ? laplacianVariance(greyscale(small)) : null;
        });
        const decision = timed("keyframe", () => selector.check({ t: f.time, matrix: f.matrix, tracking: f.tracking, sharpness, depth: Boolean(f.depth) }));
        problem = decision.hint;
        if (decision.keep) {
          kept++;
          const keyframe = timed("keyframe_read", () => read(f, o.keyframeSide));
          if (keyframe) {
            lastSent = { t: f.time, ...pose };
            timed("map_keyframe", () => {
              if (keyframe.points) map.addPoints(keyframe.points, pose.position);
              map.addKeyframe(pose, keyframe.points);
            });
            onKeyframe({ image: keyframe.image, depth: keyframe.depth, quality: KEYFRAME_QUALITY, meta: metaFor(f, keyframe, sharpness, decision.depthOnly) });
          }
        } else if (wantDepthFrame(f, decision)) {
          depthFrame(f, sharpness, small);
        }
      }

      if (f.time - lastGuide >= o.guideMs) {
        lastGuide = f.time;
        guidance = timed("guidance", () => map.guide(pose));
      }
      return problem ?? guidance;
    },
    get pose() {
      return pose;
    },
    counts: () => ({ checked, kept, depth_frames: depthFrames }),
    /** ms per step: { name: { count, mean, max } }. */
    timings() {
      const out = {};
      for (const [name, s] of Object.entries(steps)) out[name] = { count: s.count, mean: round(s.total / s.count), max: round(s.max) };
      return out;
    },
  };
}

const round = (v) => Math.round(v * 100) / 100;
