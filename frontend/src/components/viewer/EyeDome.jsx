import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import * as THREE from "three";
import { FullScreenQuad } from "three/examples/jsm/postprocessing/Pass.js";

// Eye-dome lighting (as in Potree and CloudCompare): darkens every pixel that lies behind its
// neighbours on screen. Edges and depth steps get a dark outline, so a sparse cloud reads as
// surfaces and shapes, with no normals or lights needed. Put it inside a <Canvas>: it renders
// the scene itself (into a texture, then to the screen with the shading).
export default function EyeDome({ strength = 1, radius = 1.4 }) {
  const gl = useThree((state) => state.gl);
  const scene = useThree((state) => state.scene);
  const camera = useThree((state) => state.camera);
  const size = useThree((state) => state.size);
  const dpr = useThree((state) => state.viewport.dpr);

  const target = useMemo(() => {
    const t = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType });
    t.depthTexture = new THREE.DepthTexture(1, 1);
    return t;
  }, []);
  const quad = useMemo(() => new FullScreenQuad(createMaterial()), []);
  useEffect(() => target.setSize(Math.round(size.width * dpr), Math.round(size.height * dpr)), [target, size, dpr]);
  useEffect(
    () => () => {
      target.depthTexture.dispose();
      target.dispose();
      quad.material.dispose();
      quad.dispose();
    },
    [target, quad],
  );

  // Priority 1: from now on, r3f leaves the rendering to this.
  useFrame(() => {
    gl.setRenderTarget(target);
    gl.render(scene, camera);
    gl.setRenderTarget(null);
    const u = quad.material.uniforms;
    u.colour.value = target.texture;
    u.depth.value = target.depthTexture;
    u.near.value = camera.near;
    u.far.value = camera.far;
    u.texel.value.set(radius / target.width, radius / target.height);
    u.strength.value = strength;
    quad.render(gl);
  }, 1);

  return null;
}

function createMaterial() {
  return new THREE.ShaderMaterial({
    uniforms: {
      colour: { value: null },
      depth: { value: null },
      near: { value: 0.1 },
      far: { value: 1000 },
      texel: { value: new THREE.Vector2() },
      strength: { value: 1 },
    },
    vertexShader: /* glsl */ `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = vec4(position.xy, 0.0, 1.0);
      }
    `,
    fragmentShader: /* glsl */ `
      #include <packing>
      uniform sampler2D colour;
      uniform sampler2D depth;
      uniform float near;
      uniform float far;
      uniform vec2 texel;
      uniform float strength;
      varying vec2 vUv;

      // log2 of the distance from the camera; the background counts as very far
      float logDepth(vec2 uv) {
        float d = texture2D(depth, uv).x;
        if (d >= 1.0) return log2(far);
        return log2(-perspectiveDepthToViewZ(d, near, far));
      }

      void main() {
        vec4 c = texture2D(colour, vUv);
        float d = texture2D(depth, vUv).x;
        float shade = 1.0;
        if (d < 1.0) {
          float here = logDepth(vUv);
          float response = 0.0;
          for (int i = 0; i < 8; i++) {
            float a = float(i) * 0.7853982;
            response += max(0.0, here - logDepth(vUv + texel * vec2(cos(a), sin(a))));
          }
          shade = exp(-response / 8.0 * 300.0 * strength * 0.01);
        }
        gl_FragColor = vec4(c.rgb * shade, 1.0);
        #include <colorspace_fragment>
      }
    `,
    depthTest: false,
    depthWrite: false,
  });
}
