// WebXR camera maths for the AR mode of New scan. Plain JavaScript, no DOM (timed by scripts/bench-xr.mjs).
//
// Conventions: matrices are column-major Float32Arrays of 16 as WebXR hands them out.
// XRView.transform.matrix is world-from-camera; the camera looks down -z with +y up and +x right.
// Image and depth pixels count from the top-left, y down, as in the uploaded JPEG.

// [w, h] with the long side `side` and the shape of width x height. Everything the phone reads
// (camera copies, depth grids) is sized by its long side, so portrait and landscape cost the same
// and stay within the server's limits (a 160 px wide depth grid is 356 px tall in portrait).
export function fitLongSide(side, width, height) {
  const scale = side / Math.max(width, height);
  return [Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale))];
}

// The lens in pixels of a width x height image of the view, from its projection matrix P:
// x_ndc = P[0] x / -z - P[8], so fx = P[0] w / 2 and cx = (1 - P[8]) w / 2 (y likewise, flipped).
export function intrinsicsFor(projection, width, height) {
  return {
    fx: (projection[0] * width) / 2,
    fy: (projection[5] * height) / 2,
    cx: ((1 - projection[8]) * width) / 2,
    cy: ((1 + projection[9]) * height) / 2,
  };
}

// World points (flat xyz) of every `step`-th pixel of a depth map (metres, 0 = unknown, top-left
// first) of the view with this pose and projection. Depth is the distance along the view axis.
// With `maxJump` (a share of the depth, 0 = off), pixels whose depth differs from a neighbour's by
// more are left out: at a depth edge (a chair in front of a wall) the phone's depth is smeared
// across the gap, and those points float in the air between the two.
export function unprojectDepth(depth, width, height, matrix, projection, step = 1, maxDepth = 5, maxJump = 0) {
  const out = new Float32Array(Math.ceil(height / step) * Math.ceil(width / step) * 3);
  const m = matrix;
  let n = 0;
  for (let v = 0; v < height; v += step) {
    const yNdc = 1 - (2 * (v + 0.5)) / height;
    const ay = (yNdc + projection[9]) / projection[5];
    for (let u = 0; u < width; u += step) {
      const d = depth[v * width + u];
      if (!(d > 0 && d <= maxDepth)) continue;
      if (maxJump > 0 && atEdge(depth, width, height, u, v, d * maxJump)) continue;
      const xNdc = (2 * (u + 0.5)) / width - 1;
      const x = ((xNdc + projection[8]) / projection[0]) * d;
      const y = ay * d;
      const z = -d;
      out[n++] = m[0] * x + m[4] * y + m[8] * z + m[12];
      out[n++] = m[1] * x + m[5] * y + m[9] * z + m[13];
      out[n++] = m[2] * x + m[6] * y + m[10] * z + m[14];
    }
  }
  return out.subarray(0, n);
}

// Does the depth at (u, v) differ from one of its four neighbours by more than `jump` metres?
// Unknown neighbours (0) do not count.
function atEdge(depth, width, height, u, v, jump) {
  const i = v * width + u;
  const d = depth[i];
  const far = (n) => n > 0 && Math.abs(n - d) > jump;
  return (u > 0 && far(depth[i - 1])) || (u + 1 < width && far(depth[i + 1])) || (v > 0 && far(depth[i - width])) || (v + 1 < height && far(depth[i + width]));
}

// Sample a WebXR depth (XRCPUDepthInformation) on a width x height grid of the view, top-left
// first, in metres (0 = unknown). getDepthInMeters takes normalized view coordinates, so the
// grid lines up with the camera image whatever the depth buffer's own size and rotation.
export function sampleDepth(depthInfo, width, height) {
  const out = new Float32Array(width * height);
  for (let v = 0; v < height; v++) {
    const y = (v + 0.5) / height;
    for (let u = 0; u < width; u++) {
      let d = 0;
      try {
        d = depthInfo.getDepthInMeters((u + 0.5) / width, y);
      } catch {
        d = 0;
      }
      out[v * width + u] = Number.isFinite(d) && d > 0 ? d : 0;
    }
  }
  return out;
}

export function toMillimetres(depth) {
  const out = new Uint16Array(depth.length);
  for (let i = 0; i < depth.length; i++) out[i] = Math.min(65535, Math.round(depth[i] * 1000));
  return out;
}
