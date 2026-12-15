// The WebXR side of the AR mode: an immersive-ar session (Chrome on Android, ARCore) with
// the camera image (`camera-access`), depth when the phone has it (`depth-sensing`) and the page's
// own controls drawn over the camera (`dom-overlay`).
//
// startXrSession calls onFrame(frame) for every tracked frame, inside WebXR's animation frame,
// where (and only where) the camera image can be read:
//   frame.time         XRFrame time, ms
//   frame.tracking     false when WebXR only guessed the position (pose.emulatedPosition)
//   frame.matrix       XRView.transform.matrix: world from camera, column-major, camera looks down -z
//   frame.projection   XRView.projectionMatrix
//   frame.viewMatrix   camera from world, for drawing
//   frame.depth        XRCPUDepthInformation or null
//   frame.readCamera(side) → { data (RGBA, top row first), width, height } or null, at most `side` px on the long side
//   frame.gl, frame.viewport: to draw over the camera (pointsLayer.js)
//   frame.planes       every PLANES_MS, when plane detection runs: WebXR's detected planes as
//                      [{ id, orientation: "vertical" | "horizontal", polygon: flat world xyz }];
//                      undefined on the frames between
// Untested on a phone so far: if photos come out upside down, flip FLIP_ROWS.

import { fitLongSide } from "./geometry.js";
import { translate } from "../../i18n";

const PLANES_MS = 500; // planes change slowly; reading them is a few poses and polygons

const FLIP_ROWS = true; // GL reads bottom row first; the camera texture is upright in GL terms

export async function xrSupported() {
  try {
    return Boolean(navigator.xr && (await navigator.xr.isSessionSupported("immersive-ar")));
  } catch {
    return false;
  }
}

export async function startXrSession({ overlay, onFrame, onEnd }) {
  if (!navigator.xr) {
    throw Object.assign(new Error(translate("recording.xr.noWebXr")), { hint: translate("recording.xr.noWebXrHint") });
  }
  const session = await navigator.xr.requestSession("immersive-ar", {
    requiredFeatures: ["camera-access"],
    optionalFeatures: ["depth-sensing", "dom-overlay", "plane-detection"],
    domOverlay: { root: overlay },
    depthSensing: { usagePreference: ["cpu-optimized"], dataFormatPreference: ["luminance-alpha", "float32"] },
  });
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", { xrCompatible: true, alpha: true }) ?? canvas.getContext("webgl", { xrCompatible: true, alpha: true });
  await gl.makeXRCompatible?.();
  session.updateRenderState({ baseLayer: new XRWebGLLayer(session, gl) });
  const space = await session.requestReferenceSpace("local"); // gravity-aligned, metres, origin where the session started
  const binding = new XRWebGLBinding(session, gl);
  const camera = createCameraReader(gl);
  const depthEnabled = session.depthUsage === "cpu-optimized";
  const planeIds = new Map(); // XRPlane → id (the same object stays in detectedPlanes while it lives)
  let lastPlanes = -Infinity;
  let ended = false;
  session.addEventListener("end", () => {
    ended = true;
    camera.dispose();
    onEnd?.();
  });

  function loop(time, xrFrame) {
    if (ended) return;
    session.requestAnimationFrame(loop);
    const layer = session.renderState.baseLayer;
    gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const pose = xrFrame.getViewerPose(space);
    if (!pose) {
      onFrame({ time, tracking: false, matrix: null });
      return;
    }
    const view = pose.views[0];
    let depth = null;
    if (depthEnabled) {
      try {
        depth = xrFrame.getDepthInformation(view);
      } catch {
        depth = null; // not available this frame
      }
    }
    let planes;
    if (xrFrame.detectedPlanes && time - lastPlanes >= PLANES_MS) {
      lastPlanes = time;
      planes = readPlanes(xrFrame, space, planeIds);
    }
    const viewport = layer.getViewport(view);
    gl.viewport(viewport.x, viewport.y, viewport.width, viewport.height); // else the first frames draw into a corner
    onFrame({
      time,
      tracking: !pose.emulatedPosition,
      matrix: view.transform.matrix,
      projection: view.projectionMatrix,
      viewMatrix: view.transform.inverse.matrix,
      depth,
      planes,
      gl,
      viewport,
      readCamera(side) {
        const image = view.camera ? camera.read(binding, view.camera, side) : null;
        gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer); // back to drawing over the camera
        gl.viewport(viewport.x, viewport.y, viewport.width, viewport.height);
        return image;
      },
    });
  }
  session.requestAnimationFrame(loop);
  const planesEnabled = Boolean(session.enabledFeatures?.includes("plane-detection"));
  return { session, gl, depthEnabled, planesEnabled, end: () => (ended ? Promise.resolve() : session.end()) };
}

// WebXR's detected planes in the world: each polygon (in the plane's own space, y = 0) moved by
// the plane's pose. Planes without an orientation are skipped.
function readPlanes(xrFrame, space, ids) {
  const out = [];
  for (const plane of xrFrame.detectedPlanes) {
    if (plane.orientation !== "vertical" && plane.orientation !== "horizontal") continue;
    const pose = xrFrame.getPose(plane.planeSpace, space);
    if (!pose) continue;
    if (!ids.has(plane)) ids.set(plane, ids.size + 1);
    const m = pose.transform.matrix;
    const polygon = new Float32Array(plane.polygon.length * 3);
    plane.polygon.forEach((p, i) => {
      polygon[3 * i] = m[0] * p.x + m[4] * p.y + m[8] * p.z + m[12];
      polygon[3 * i + 1] = m[1] * p.x + m[5] * p.y + m[9] * p.z + m[13];
      polygon[3 * i + 2] = m[2] * p.x + m[6] * p.y + m[10] * p.z + m[14];
    });
    out.push({ id: ids.get(plane), orientation: plane.orientation, polygon });
  }
  return out;
}

// Copies the camera texture (only valid inside the animation frame) into a small framebuffer of
// the wanted size and reads it back: one GPU scale-down and one readPixels per call.
function createCameraReader(gl) {
  const program = compile(
    gl,
    "attribute vec2 p; varying vec2 uv; void main() { uv = p * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }",
    "precision mediump float; varying vec2 uv; uniform sampler2D image; void main() { gl_FragColor = texture2D(image, uv); }"
  );
  const quad = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, quad);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const location = gl.getAttribLocation(program, "p");
  const targets = new Map(); // "w x h" → { framebuffer, texture }

  function target(width, height) {
    const key = `${width}x${height}`;
    if (!targets.has(key)) {
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      const framebuffer = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
      targets.set(key, { framebuffer, texture });
    }
    return targets.get(key);
  }

  return {
    read(binding, xrCamera, side) {
      const texture = binding.getCameraImage(xrCamera);
      if (!texture) return null;
      const [w, h] = fitLongSide(Math.min(side, Math.max(xrCamera.width, xrCamera.height)), xrCamera.width, xrCamera.height);
      gl.bindFramebuffer(gl.FRAMEBUFFER, target(w, h).framebuffer);
      gl.viewport(0, 0, w, h);
      gl.disable(gl.BLEND);
      gl.useProgram(program);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.uniform1i(gl.getUniformLocation(program, "image"), 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, quad);
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, 2, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      const pixels = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
      gl.disableVertexAttribArray(location);
      return { data: FLIP_ROWS ? flipRows(pixels, w, h) : pixels, width: w, height: h };
    },
    dispose() {
      for (const { framebuffer, texture } of targets.values()) {
        gl.deleteFramebuffer(framebuffer);
        gl.deleteTexture(texture);
      }
      targets.clear();
    },
  };
}

function flipRows(pixels, width, height) {
  const out = new Uint8Array(pixels.length);
  const row = width * 4;
  for (let y = 0; y < height; y++) out.set(pixels.subarray(y * row, (y + 1) * row), (height - 1 - y) * row);
  return out;
}

export function compile(gl, vertexSource, fragmentSource) {
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, vertexSource],
    [gl.FRAGMENT_SHADER, fragmentSource],
  ]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
  return program;
}

// The RGBA pixels as a JPEG Blob (the browser encodes it off the main thread where it can).
export async function encodeJpeg({ data, width, height }, quality = 0.9) {
  const image = new ImageData(new Uint8ClampedArray(data.buffer, data.byteOffset, data.byteLength), width, height);
  if (typeof OffscreenCanvas !== "undefined") {
    const canvas = new OffscreenCanvas(width, height);
    canvas.getContext("2d").putImageData(image, 0, 0);
    return canvas.convertToBlob({ type: "image/jpeg", quality });
  }
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  canvas.getContext("2d").putImageData(image, 0, 0);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
}
