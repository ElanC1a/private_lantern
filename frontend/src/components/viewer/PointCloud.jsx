import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import * as THREE from "three";

const TIER_SIZE = [1, 0.7, 0.5]; // disk diameter, times that of a core point
const TIER_FADE = [0, 0.5, 0.7]; // how far the colour goes towards a dim grey (into the dark background)

// Draws a cloud of coloured points as small round disks of real-world size: near points are big,
// far ones small, so the cloud reads as surfaces instead of a flat speckle.
//
// `cloud` = { positions: Float32Array [x,y,z, ...], colors: Float32Array [r,g,b, ...] (sRGB, 0–1),
//             normals?: Float32Array [nx,ny,nz, ...] }
// With normals, every disk lies in its surface (it turns into an ellipse when seen at an angle)
// and is lit by them. Without, the disks face the viewer.
// `cloud.tiers` (optional, Float32Array, one per point: 0 core, 1 gap, 2 last resort; see
// api/viewer.js tiersOf): the points an AR scan only filled holes with are drawn smaller and fainter,
// so those areas read as uncertain (TIER_SIZE, TIER_FADE).
// `faded` makes it grey and see-through, used as background in the "Changes" view.
// `size` is the disk diameter in model units; by default it follows the spacing of the points.
export default function PointCloud({ cloud, faded = false, size, tint }) {
  const camera = useThree((state) => state.camera);
  const height = useThree((state) => state.size.height);
  const dpr = useThree((state) => state.viewport.dpr);
  const hasNormals = Boolean(cloud.normals);
  const hasTiers = Boolean(cloud.tiers);

  const geometry = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(cloud.positions, 3));
    g.setAttribute("color", new THREE.BufferAttribute(cloud.colors, 3));
    if (cloud.normals) g.setAttribute("normal", new THREE.BufferAttribute(cloud.normals, 3));
    if (cloud.tiers) g.setAttribute("tier", new THREE.BufferAttribute(cloud.tiers, 1));
    return g;
  }, [cloud]);
  const diameter = useMemo(() => size ?? pointSpacing(cloud.positions) * 1.05, [cloud, size]);
  const material = useMemo(() => createPointMaterial(hasNormals, hasTiers), [hasNormals, hasTiers]);
  useEffect(() => () => geometry.dispose(), [geometry]);
  useEffect(() => () => material.dispose(), [material]);

  useEffect(() => {
    material.uniforms.diameter.value = diameter;
    material.uniforms.tint.value.set(tint ?? (faded ? "#9a9aa3" : "#ffffff"));
    material.uniforms.useTint.value = faded || tint ? 1 : 0;
    material.uniforms.opacity.value = faded ? 0.35 : 1;
    material.transparent = faded;
    material.depthWrite = !faded;
  }, [material, diameter, faded, tint]);

  // Pixels per model unit at distance 1, so a disk of `diameter` covers the right number of pixels.
  useFrame(() => {
    const fov = camera.isPerspectiveCamera ? camera.fov : 50;
    material.uniforms.pixelsPerUnit.value = (height * dpr) / (2 * Math.tan(THREE.MathUtils.degToRad(fov) / 2));
  });

  return <points geometry={geometry} material={material} />;
}

function createPointMaterial(hasNormals, hasTiers) {
  const defines = {};
  if (hasNormals) defines.HAS_NORMALS = "";
  if (hasTiers) defines.HAS_TIERS = "";
  const perTier = ([core, gap, last]) => `(tier < 0.5 ? ${core.toFixed(2)} : tier < 1.5 ? ${gap.toFixed(2)} : ${last.toFixed(2)})`;
  return new THREE.ShaderMaterial({
    defines,
    uniforms: {
      diameter: { value: 0.05 },
      pixelsPerUnit: { value: 500 },
      tint: { value: new THREE.Color("#ffffff") },
      useTint: { value: 0 },
      opacity: { value: 1 },
    },
    vertexShader: /* glsl */ `
      uniform float diameter;
      uniform float pixelsPerUnit;
      attribute vec3 color;
      varying vec3 vColor;
      varying float vFade;
      #ifdef HAS_NORMALS
        varying vec3 vNormal;
      #endif
      #ifdef HAS_TIERS
        attribute float tier;
      #endif
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        gl_Position = projectionMatrix * mv;
        float scale = 1.0;
        vFade = 0.0;
        #ifdef HAS_TIERS
          scale = ${perTier(TIER_SIZE)};
          vFade = ${perTier(TIER_FADE)};
        #endif
        gl_PointSize = clamp(scale * diameter * pixelsPerUnit / max(-mv.z, 1e-3), 1.5 * scale, 32.0);
        vColor = pow(color, vec3(2.2)); // sRGB in, linear for the renderer
        #ifdef HAS_NORMALS
          vNormal = normalize(normalMatrix * normal);
        #endif
      }
    `,
    fragmentShader: /* glsl */ `
      uniform vec3 tint;
      uniform float useTint;
      uniform float opacity;
      varying vec3 vColor;
      varying float vFade;
      #ifdef HAS_NORMALS
        varying vec3 vNormal;
      #endif
      void main() {
        vec2 p = gl_PointCoord * 2.0 - 1.0;
        p.y = -p.y;
        float shade = 1.0;
        #ifdef HAS_NORMALS
          // The disk lies in the plane of its normal: a screen offset p is on it at depth dz, and
          // inside it while |(p, dz)| <= 1. Seen edge-on that is a thin ellipse; keep it visible.
          vec3 n = vNormal;
          float nz = max(abs(n.z), 0.3);
          float dz = -(n.x * p.x + n.y * p.y) / nz;
          if (dot(p, p) + dz * dz > 1.0) discard;
          // A soft light from above and behind the viewer: surfaces turned away are darker.
          vec3 light = normalize(vec3(0.3, 0.7, 0.65));
          shade = 0.62 + 0.38 * abs(dot(n, light));
        #else
          if (dot(p, p) > 1.0) discard;
        #endif
        vec3 base = useTint > 0.5 ? pow(tint, vec3(2.2)) : vColor;
        // faint: a filled hole, measured less well (greyer and darker, towards the dark background)
        base = mix(base, vec3(dot(base, vec3(0.2126, 0.7152, 0.0722)) * 0.55), vFade);
        gl_FragColor = vec4(base * shade, opacity);
        #include <colorspace_fragment>
      }
    `,
  });
}

// Typical distance between neighbouring points, from the area of the cloud's bounding box: the
// points lie on surfaces (walls, floor, furniture), so their spacing goes with sqrt(area / N).
function pointSpacing(positions) {
  const n = positions.length / 3;
  if (n < 2) return 0.05;
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  const step = Math.max(1, Math.floor(n / 5000));
  const values = [[], [], []];
  for (let i = 0; i < n; i += step) for (let k = 0; k < 3; k++) values[k].push(positions[3 * i + k]);
  for (let k = 0; k < 3; k++) {
    values[k].sort((a, b) => a - b);
    lo[k] = values[k][Math.floor(0.05 * values[k].length)];
    hi[k] = values[k][Math.floor(0.95 * values[k].length) - 1] ?? lo[k];
  }
  const [x, y, z] = [0, 1, 2].map((k) => Math.max(hi[k] - lo[k], 1e-6));
  const area = 2 * (x * y + y * z + x * z);
  return Math.sqrt(area / n);
}
