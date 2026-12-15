// One look for the dots drawn over the camera in both scanning modes, from "only the phone saw it"
// to "in the model". The AR dots (components/xr/pointsLayer.js, raw WebGL), the Live points
// (components/live/StructureOverlay.jsx, three.js) and the tutorials' swatches (help/parts.jsx)
// all take their colour, size, rim and ring from here, so the same meaning looks the same.
//
//   seen       amber, small (0.55x), faint (40%), no edge: only the phone saw this surface; not
//              sent. AR only (live depth). Live has nothing like it: the phone there sees no 3D.
//   sent       green, medium (1x), 80%, a thin dark rim so it holds on white walls: the server
//              has it, but it is not confirmed / not in the model yet. AR: an uploaded frame's
//              depth hit it. Live: triangulated by the server since the model was last rebuilt.
//   confirmed  blue, large (1.6x), opaque, a white ring inside a dark rim (the light-and-dark edge
//              stands out on white, grey, wood and dark surfaces alike): in the model. AR:
//              uploaded depth from two places agrees. Live: a point of the server's rough model.
//
// The order reads blue first, green second, amber last. Where dots overlap, blue is drawn on top.

export const DOT_SEEN = 0;
export const DOT_SENT = 1;
export const DOT_CONFIRMED = 2;

export const DOT_STYLES = [
  { name: "seen", rgb: [0.95, 0.55, 0.1], alpha: 0.4, scale: 0.55 },
  { name: "sent", rgb: [0.25, 0.85, 0.45], alpha: 0.8, scale: 1 },
  { name: "confirmed", rgb: [0.2, 0.55, 1.0], alpha: 1, scale: 1.6 },
];

const RIM_RGB = [0.04, 0.06, 0.12]; // the dark outermost band of sent and confirmed dots
const RIM_FROM = 0.74; // r (0 centre, 1 edge) where the rim starts...
const RIM_TO = 0.8; // ...and is fully dark
const RIM_ALPHA = [0.6, 0.85]; // the rim's opacity: sent, confirmed
const RING_FROM = 0.48; // confirmed: white from about here outwards (inside the rim)
const RING_TO = 0.56;

// Live draws at a fixed size (its model has no scale, so no distance to size by): the sent dot's
// diameter in CSS pixels. AR sizes its dots by distance (pointsLayer.js), about this near a wall.
export const LIVE_DOT_PX = 4;

const vec3 = ([r, g, b]) => `vec3(${r.toFixed(3)}, ${g.toFixed(3)}, ${b.toFixed(3)})`;
const f = (x) => x.toFixed(3);
const [SEEN, SENT, CONFIRMED] = DOT_STYLES;

// GLSL (ES 1.0 and 3.0). For the vertex shader: the scale of a dot's size for its state.
export const DOT_SCALE_GLSL = `
float dotScale(float state) {
  return state < 0.5 ? ${f(SEEN.scale)} : (state < 1.5 ? ${f(SENT.scale)} : ${f(CONFIRMED.scale)});
}`;

// For the fragment shader: a dot's colour and alpha at r (0 at its centre, 1 at its edge; discard
// beyond 1 before calling).
export const DOT_COLOUR_GLSL = `
vec4 dotColour(float state, float r) {
  float sent = step(0.5, state); // sent or confirmed
  float confirmed = step(1.5, state);
  vec3 colour = mix(mix(${vec3(SEEN.rgb)}, ${vec3(SENT.rgb)}, sent), ${vec3(CONFIRMED.rgb)}, confirmed);
  float alpha = mix(mix(${f(SEEN.alpha)}, ${f(SENT.alpha)}, sent), ${f(CONFIRMED.alpha)}, confirmed);
  float ring = confirmed * smoothstep(${f(RING_FROM)}, ${f(RING_TO)}, r); // white from here outwards
  float rim = sent * smoothstep(${f(RIM_FROM)}, ${f(RIM_TO)}, r);         // dark outermost band
  colour = mix(colour, vec3(1.0), ring);
  colour = mix(colour, ${vec3(RIM_RGB)}, rim);
  alpha = mix(alpha, mix(${f(RIM_ALPHA[0])}, ${f(RIM_ALPHA[1])}, confirmed), rim);
  return vec4(colour, alpha * (1.0 - smoothstep(0.9, 1.0, r)));
}`;

// The same dot in CSS, for the tutorials: a style for a round element `px` wide (the sent size).
export function dotCss(state, px = 12) {
  const s = DOT_STYLES[state];
  const d = Math.round(px * s.scale * 10) / 10;
  const rgba = (rgb, a) => `rgba(${rgb.map((v) => Math.round(v * 255)).join(", ")}, ${a})`;
  const rim = (d / 2) * (1 - RIM_FROM);
  const shadows = [];
  if (state >= DOT_SENT) shadows.push(`inset 0 0 0 ${rim.toFixed(1)}px ${rgba(RIM_RGB, RIM_ALPHA[state === DOT_CONFIRMED ? 1 : 0])}`);
  if (state === DOT_CONFIRMED) shadows.push(`inset 0 0 0 ${((d / 2) * (1 - RING_FROM)).toFixed(1)}px #fff`);
  return { width: d, height: d, borderRadius: "50%", background: rgba(s.rgb, s.alpha), boxShadow: shadows.join(", ") || undefined };
}
