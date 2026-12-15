// Hides the room-map dots (pointsLayer.js) that something real stands in front of from where the
// phone is now: a dot on the wall behind the sofa, or in the next room through a wall, is not
// drawn while the sofa or the wall is in the way, and comes back when the phone moves past it.
//
// How: the phone's live depth (WebXR depth sensing, cpu-optimized: the same XRCPUDepthInformation
// capture.js reads) goes to the GPU once a frame as a small texture (ARCore: about 160 x 90, 30 kB),
// and the dots' vertex shader looks up, per dot, the measured depth where the dot lands on the
// screen. A dot farther than what the phone measures there, by more than a margin, is occluded.
// One texture upload a frame and five texture reads per dot on the GPU: nothing measurable next to
// the camera image. Testing the dots on the CPU instead would cost milliseconds a frame for tens of
// thousands of dots and re-upload them every frame.
//
// Rules, so a doubt always shows the dot:
//   - no depth this frame (not supported, not ready, or the data cannot be read): every dot shows;
//   - a dot outside what the depth map covers, or where the depth is unknown (0): it shows;
//   - at an object's edge the depth is smeared across the gap: the farthest of the dot's depth
//     texel and its four neighbours counts, so wall dots next to a chair are not eaten by it;
//   - the margin grows with distance (depth noise and drift do): MARGIN + MARGIN_SHARE x depth,
//     so a dot on the surface the phone measures is never hidden by the noise of that surface.
//
// Coordinates (WebXR depth sensing): normalized view coordinates have their origin top-left, x to
// the right, y down, 0..1 over the view; normDepthBufferFromNormView takes them to the depth
// buffer's own 0..1 coordinates (it also turns a landscape buffer for a portrait screen); the
// buffer is row-major from its first row, a raw value times rawValueToMeters is the depth in metres
// along the view axis (as clip w of a perspective projection, and as geometry.js unprojects it).
//
// `dotVisibility` is the shader's test in JavaScript, for scripts/test-xr-occlusion.mjs: keep the
// two the same.

export const OCCLUSION_DEFAULTS = {
  margin: 0.12, // metres a dot may lie behind the measured surface and still show...
  marginShare: 0.06, // ...plus this share of the measured depth (6 cm more at 1 m)
  occludedAlpha: 0, // 0: occluded dots are not drawn; e.g. 0.15 to keep a ghost of them
};

// What the shader needs of this frame's depth, or null (then every dot shows):
//   bytes   LUMINANCE_ALPHA texture data, low byte then high byte of a 16-bit raw value per texel
//   scale   metres per raw value
//   uvTransform  normDepthBufferFromNormView, column-major
// "luminance-alpha" (also called "unsigned-short") data is uploaded as it is; float32 data is
// turned into millimetres first (one pass over ~15k values). The format is read from the size of
// the data, so the session does not have to be asked.
export function depthTexture(depth, scratch = {}) {
  if (!depth) return null;
  try {
    const { width, height, rawValueToMeters } = depth;
    const view = ArrayBuffer.isView(depth.data) ? depth.data : null; // the spec says ArrayBuffer; a typed array works too
    const data = view ? view.buffer : depth.data;
    const offset = view ? view.byteOffset : 0;
    const uvTransform = depth.normDepthBufferFromNormView?.matrix;
    if (!data || !width || !height || !uvTransform || !(rawValueToMeters > 0)) return null;
    const n = width * height;
    const bytes = view ? view.byteLength : data.byteLength;
    if (bytes === 2 * n) return { bytes: new Uint8Array(data, offset, 2 * n), width, height, scale: rawValueToMeters, uvTransform };
    if (bytes === 4 * n) {
      const raw = new Float32Array(data, offset, n);
      if (scratch.mm?.length !== n) scratch.mm = new Uint16Array(n);
      const mm = scratch.mm;
      const toMm = rawValueToMeters * 1000;
      for (let i = 0; i < n; i++) {
        const v = raw[i] * toMm;
        mm[i] = v > 0 ? (v < 65535 ? v + 0.5 : 65535) : 0; // Uint16Array truncates: + 0.5 rounds
      }
      return { bytes: new Uint8Array(mm.buffer, 0, 2 * n), width, height, scale: 0.001, uvTransform };
    }
    return null;
  } catch {
    return null; // data read outside its frame, or a browser without these fields
  }
}

// The vertex shader's half. `occlusion(clip)` is 1 for a dot to draw as usual, occludedAlpha for
// one something stands in front of. LUMINANCE_ALPHA gives the low byte in .r and the high in .a.
export const OCCLUSION_GLSL = `
uniform sampler2D depthMap;
uniform mat4 depthUv;        // normDepthBufferFromNormView
uniform vec2 depthTexel;     // 1 / depth width, 1 / depth height
uniform float depthScale;    // metres per raw value; 0: no depth this frame
uniform vec2 depthMargin;    // metres, share of the measured depth
uniform float occludedAlpha;

float depthAt(vec2 uv) {
  vec2 la = texture2D(depthMap, uv).ra;
  return (la.x * 255.0 + la.y * 65280.0) * depthScale;
}

float occlusion(vec4 clip) {
  if (depthScale <= 0.0 || clip.w <= 0.0) return 1.0;
  vec2 ndc = clip.xy / clip.w;
  vec2 uv = (depthUv * vec4(0.5 + 0.5 * ndc.x, 0.5 - 0.5 * ndc.y, 0.0, 1.0)).xy;
  if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) return 1.0;
  float centre = depthAt(uv);
  if (centre <= 0.0) return 1.0;
  float far = max(max(centre, max(depthAt(uv + vec2(depthTexel.x, 0.0)), depthAt(uv - vec2(depthTexel.x, 0.0)))),
                  max(depthAt(uv + vec2(0.0, depthTexel.y)), depthAt(uv - vec2(0.0, depthTexel.y))));
  return clip.w > far + depthMargin.x + depthMargin.y * far ? occludedAlpha : 1.0;
}`;

// In place of OCCLUSION_GLSL where the GPU cannot read textures in a vertex shader: every dot shows.
export const NO_OCCLUSION_GLSL = "float occlusion(vec4 clip) { return 1.0; }";

// Vertex texture reads: guaranteed in WebGL 2, present on every ARCore phone's WebGL 1 too.
export const canOcclude = (gl) => gl.getParameter(gl.MAX_VERTEX_TEXTURE_IMAGE_UNITS) > 0;

// The GPU side (only where canOcclude): one LUMINANCE_ALPHA texture, refilled every frame with
// depth. `bind(uniforms)` before drawing sets the uniforms (depthScale 0 when there is no depth) and returns whether
// occlusion is on for this frame.
export function createDepthOcclusion(gl, options = {}) {
  const o = { ...OCCLUSION_DEFAULTS, ...options };
  const unit = 1; // the camera reader (xrSession.js) uses unit 0
  const texture = gl.createTexture();
  const scratch = {};
  let size = [0, 0];
  let current = null; // this frame's depthTexture()
  gl.activeTexture(gl.TEXTURE0 + unit);
  gl.bindTexture(gl.TEXTURE_2D, texture);
  for (const [p, v] of [
    [gl.TEXTURE_MIN_FILTER, gl.NEAREST], // packed bytes must not be blended
    [gl.TEXTURE_MAG_FILTER, gl.NEAREST],
    [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
    [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
  ])
    gl.texParameteri(gl.TEXTURE_2D, p, v);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE_ALPHA, 1, 1, 0, gl.LUMINANCE_ALPHA, gl.UNSIGNED_BYTE, new Uint8Array(2));
  gl.activeTexture(gl.TEXTURE0);

  return {
    /** This frame's XRCPUDepthInformation (or null): uploads it. Returns whether there is depth to test against. */
    upload(depth) {
      current = depthTexture(depth, scratch);
      if (!current) return false;
      const { bytes, width, height } = current;
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 2); // rows of 2 x width bytes
      if (size[0] === width && size[1] === height) gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, width, height, gl.LUMINANCE_ALPHA, gl.UNSIGNED_BYTE, bytes);
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE_ALPHA, width, height, 0, gl.LUMINANCE_ALPHA, gl.UNSIGNED_BYTE, bytes);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
      gl.activeTexture(gl.TEXTURE0);
      size = [width, height];
      return true;
    },
    /** The uniforms of OCCLUSION_GLSL (locations by name) in the program in use, for this frame. */
    bind(uniforms) {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.activeTexture(gl.TEXTURE0);
      gl.uniform1i(uniforms.depthMap, unit);
      gl.uniform1f(uniforms.depthScale, current ? current.scale : 0);
      if (!current) return false;
      gl.uniformMatrix4fv(uniforms.depthUv, false, current.uvTransform);
      gl.uniform2f(uniforms.depthTexel, 1 / current.width, 1 / current.height);
      gl.uniform2f(uniforms.depthMargin, o.margin, o.marginShare);
      gl.uniform1f(uniforms.occludedAlpha, o.occludedAlpha);
      return true;
    },
    uniformNames: ["depthMap", "depthUv", "depthTexel", "depthScale", "depthMargin", "occludedAlpha"],
    dispose() {
      gl.deleteTexture(texture);
    },
  };
}

// The shader's test for one dot (world xyz) in JavaScript: 1 drawn, occludedAlpha hidden or faded.
// tex: depthTexture(...) or null; view: camera from world; projection: the view's projection.
export function dotVisibility(point, view, projection, tex, o = OCCLUSION_DEFAULTS) {
  if (!tex) return 1;
  const [x, y, z] = point;
  const v = view;
  const cx = v[0] * x + v[4] * y + v[8] * z + v[12];
  const cy = v[1] * x + v[5] * y + v[9] * z + v[13];
  const cz = v[2] * x + v[6] * y + v[10] * z + v[14];
  const cw = v[3] * x + v[7] * y + v[11] * z + v[15];
  const p = projection;
  const clipX = p[0] * cx + p[4] * cy + p[8] * cz + p[12] * cw;
  const clipY = p[1] * cx + p[5] * cy + p[9] * cz + p[13] * cw;
  const clipW = p[3] * cx + p[7] * cy + p[11] * cz + p[15] * cw;
  if (!(clipW > 0)) return 1;
  const nu = 0.5 + (0.5 * clipX) / clipW;
  const nv = 0.5 - (0.5 * clipY) / clipW;
  const m = tex.uvTransform;
  const u = m[0] * nu + m[4] * nv + m[12];
  const w = m[1] * nu + m[5] * nv + m[13];
  if (u < 0 || w < 0 || u > 1 || w > 1) return 1;
  const centre = texelDepth(tex, u, w);
  if (!(centre > 0)) return 1;
  const du = 1 / tex.width;
  const dv = 1 / tex.height;
  const far = Math.max(centre, texelDepth(tex, u + du, w), texelDepth(tex, u - du, w), texelDepth(tex, u, w + dv), texelDepth(tex, u, w - dv));
  return clipW > far + o.margin + o.marginShare * far ? o.occludedAlpha : 1;
}

// Nearest-texel lookup with clamp-to-edge, as the GPU samples the texture.
function texelDepth(tex, u, v) {
  const i = Math.min(tex.width - 1, Math.max(0, Math.floor(u * tex.width)));
  const j = Math.min(tex.height - 1, Math.max(0, Math.floor(v * tex.height)));
  const k = 2 * (j * tex.width + i);
  return (tex.bytes[k] + 256 * tex.bytes[k + 1]) * tex.scale;
}
