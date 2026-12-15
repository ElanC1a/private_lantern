// Draws the room map's 3D points over the camera image in the WebXR session, in the three states
// of roomMap.js: amber where the phone only saw the surface (not in the upload), green where an
// uploaded frame's depth hit it, blue where uploaded depth from two places agrees (confirmed). So
// the person scanning sees on the walls themselves what is done. Colours, sizes, rims and rings
// are the shared dot styles (components/scan/dotStyles.js), the same as the Live scan's points:
// amber small and faint, green medium with a dark rim, blue large with a white ring inside a dark
// rim. roomMap.points() lists amber first and blue last, so in this one draw call blue lands on top
// where dots overlap. Raw WebGL (one buffer per attribute, one draw call): three.js would add a
// second renderer to keep in step with the WebXR session for a few thousand dots.
//
// Dots something real stands in front of (the wall behind the sofa) are not drawn: the vertex
// shader compares each dot with the phone's live depth (occlusion.js). Without depth that frame,
// every dot is drawn as before. Hiding only takes dots away, so the order above stays.

import { canOcclude, createDepthOcclusion, NO_OCCLUSION_GLSL, OCCLUSION_GLSL } from "./occlusion";
import { compile } from "./xrSession";
import { DOT_COLOUR_GLSL, DOT_SCALE_GLSL } from "../scan/dotStyles";

const vertex = (occlusionGlsl) => `
attribute vec3 position;
attribute float state;
uniform mat4 projection;
uniform mat4 view;
varying float vState;
varying float vShown;
${occlusionGlsl}
${DOT_SCALE_GLSL}
void main() {
  gl_Position = projection * view * vec4(position, 1.0);
  vShown = occlusion(gl_Position);
  gl_PointSize = max(clamp(36.0 / gl_Position.w, 2.0, 10.0) * dotScale(state), 1.5); // amber, green, blue: dotStyles.js
  vState = state;
  if (vShown <= 0.0) gl_Position = vec4(2.0, 2.0, 2.0, 1.0); // hidden: outside the view, no fragments
}`;

// state: 0 amber, 1 green, 2 blue (dotStyles.js). r: 0 at the dot's centre, 1 at its edge.
const FRAGMENT = `
precision mediump float;
varying float vState;
varying float vShown; // 1, or occludedAlpha for a dot behind something (occlusion.js)
${DOT_COLOUR_GLSL}
void main() {
  float r = 2.0 * length(gl_PointCoord - 0.5);
  if (r > 1.0) discard;
  vec4 colour = dotColour(vState, r);
  gl_FragColor = vec4(colour.rgb, vShown * colour.a);
}`;

// options.occlusion: occlusion.js's options, or false to draw every dot (?occlusion=0 on the page).
export function createPointsLayer(gl, options = {}) {
  const occluding = options.occlusion !== false && canOcclude(gl);
  const program = compile(gl, vertex(occluding ? OCCLUSION_GLSL : NO_OCCLUSION_GLSL), FRAGMENT);
  const occlusion = occluding ? createDepthOcclusion(gl, options.occlusion) : null;
  const positions = gl.createBuffer();
  const states = gl.createBuffer();
  const at = { position: gl.getAttribLocation(program, "position"), state: gl.getAttribLocation(program, "state") };
  const uniforms = {};
  for (const name of ["projection", "view", ...(occlusion?.uniformNames ?? [])]) uniforms[name] = gl.getUniformLocation(program, name);
  let count = 0;
  let version = -1;

  return {
    get version() {
      return version;
    },
    get count() {
      return count;
    },
    /** points: { xyz, state, version } from roomMap.points(); uploads only when the version changed. */
    update(points) {
      if (points.version === version) return;
      version = points.version;
      count = points.state.length;
      gl.bindBuffer(gl.ARRAY_BUFFER, positions);
      gl.bufferData(gl.ARRAY_BUFFER, points.xyz, gl.DYNAMIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, states);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(points.state), gl.DYNAMIC_DRAW);
    },
    /** depth: this frame's XRCPUDepthInformation, or null (every dot drawn). Returns whether
     * occlusion was on for this frame. */
    draw(projection, viewMatrix, depth = null) {
      if (!count) return false;
      gl.useProgram(program);
      let occluded = false;
      if (occlusion) {
        occlusion.upload(depth);
        occluded = occlusion.bind(uniforms);
      }
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      gl.uniformMatrix4fv(uniforms.projection, false, projection);
      gl.uniformMatrix4fv(uniforms.view, false, viewMatrix);
      gl.bindBuffer(gl.ARRAY_BUFFER, positions);
      gl.enableVertexAttribArray(at.position);
      gl.vertexAttribPointer(at.position, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, states);
      gl.enableVertexAttribArray(at.state);
      gl.vertexAttribPointer(at.state, 1, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.POINTS, 0, count);
      gl.disableVertexAttribArray(at.position);
      gl.disableVertexAttribArray(at.state);
      return occluded;
    },
    dispose() {
      occlusion?.dispose();
    },
  };
}
