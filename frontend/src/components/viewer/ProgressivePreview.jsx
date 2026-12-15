import { OrbitControls } from "@react-three/drei";
import { Canvas, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { getPreview } from "../../api/live";
import { useLocale, useT } from "../../i18n";
import { hasWebGL } from "../../utils/device";
import ErrorBoundary from "../ErrorBoundary";
import EyeDome from "./EyeDome";
import PointCloud from "./PointCloud";

// The model while the backend builds it, filling in step by step. The scan status says which
// preview is newest (`version`); this fetches each new one and swaps it in place. All previews of
// one run share one frame (+y up), so the view stays where the user left it.
export default function ProgressivePreview({ scanId, version }) {
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);
  const t = useT();
  const locale = useLocale();
  const loading = useRef(null); // version being fetched, so a poll does not fetch it twice

  useEffect(() => {
    if (!version || preview?.version >= version || loading.current >= version) return;
    loading.current = version;
    getPreview(scanId)
      .then((p) => setPreview((old) => (old && old.version >= p.version ? old : p)))
      .catch((err) => setError(err.message))
      .finally(() => (loading.current = null));
  }, [scanId, version, preview]);

  const [webgl] = useState(hasWebGL); // asked once: can this browser draw 3D at all?
  if (!webgl) {
    return <div className="preview preview-empty">{t("viewer.preview.noWebgl")}</div>;
  }
  if (!preview) {
    return <div className="preview preview-empty">{error ? t("viewer.preview.unavailable", { error }) : t("viewer.preview.soon")}</div>;
  }
  return (
    <div className="preview" role="img" aria-label={t("viewer.preview.label", { points: (preview.positions.length / 3).toLocaleString(locale) })}>
      <ErrorBoundary fallback={<div className="preview preview-empty">{t("viewer.preview.drawError")}</div>}>
        <Canvas camera={{ fov: 50, near: 0.01, far: 1000 }}>
          <color attach="background" args={["#14151a"]} />
          <PreviewScene preview={preview} />
        </Canvas>
      </ErrorBoundary>
      <p className="preview-help">
        <span className="for-mouse">{t("viewer.preview.mouse")}</span>
        <span className="for-touch">{t("viewer.preview.touch")}</span>
      </p>
    </div>
  );
}

function PreviewScene({ preview }) {
  const controls = useRef(null);
  const camera = useThree((state) => state.camera);
  const framed = useRef(false);

  const cloud = useMemo(() => ({ positions: preview.positions, colors: pointColours(preview), normals: preview.normals }), [preview]);
  const cameras = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(preview.cameras, 3));
    return g;
  }, [preview]);
  useEffect(() => () => cameras.dispose(), [cameras]);

  // Frame the model once. Later previews keep the user's view: that is the point of the shared frame.
  useEffect(() => {
    if (framed.current || !controls.current || preview.positions.length === 0) return;
    const { centre, size } = robustBounds(preview.positions);
    // The model's units are arbitrary (a thin scan can be tiny): keep it between the clip planes.
    camera.near = size / 1000;
    camera.far = size * 1000;
    camera.updateProjectionMatrix();
    camera.position.set(centre.x + 0.2 * size, centre.y + 0.9 * size, centre.z + 1.1 * size);
    controls.current.target.copy(centre);
    controls.current.update();
    framed.current = true;
  }, [preview, camera]);

  return (
    <>
      {/* disk size follows the spacing of the points: the model has no metric scale */}
      <PointCloud cloud={cloud} />
      <points geometry={cameras}>
        <pointsMaterial color="#ffb020" size={5} sizeAttenuation={false} />
      </points>
      <OrbitControls ref={controls} makeDefault />
      <EyeDome />
    </>
  );
}

// Real colours if the preview has them; COLMAP only colours points at the very end, so the
// previews in between are shaded by height (blue at the floor to white at the ceiling).
function pointColours({ positions, colors }) {
  const out = new Float32Array(positions.length);
  if (colors.some((c) => c !== 0)) {
    for (let i = 0; i < colors.length; i++) out[i] = colors[i] / 255;
    return out;
  }
  const ys = positions.filter((_, i) => i % 3 === 1);
  const [lo, hi] = [quantile(ys, 0.02), quantile(ys, 0.98)];
  const low = new THREE.Color("#2b6cff");
  const high = new THREE.Color("#e8f4ff");
  const c = new THREE.Color();
  for (let i = 0; i < ys.length; i++) {
    c.lerpColors(low, high, THREE.MathUtils.clamp((ys[i] - lo) / (hi - lo || 1), 0, 1));
    out.set([c.r, c.g, c.b], 3 * i);
  }
  return out;
}

// Centre and size of the points around their median: the 80% nearest to it. Thin real scans can
// have more than a few percent of floaters far away, which must not decide the view.
function robustBounds(positions) {
  const axis = (k) => positions.filter((_, i) => i % 3 === k);
  const [x, y, z] = [0, 1, 2].map(axis);
  const median = new THREE.Vector3(quantile(x, 0.5), quantile(y, 0.5), quantile(z, 0.5));
  const distance = x.map((_, i) => Math.hypot(x[i] - median.x, y[i] - median.y, z[i] - median.z));
  const reach = quantile(distance, 0.8);
  const near = x.map((_, i) => i).filter((i) => distance[i] <= reach);
  const lo = [x, y, z].map((v) => quantile(near.map((i) => v[i]), 0.02));
  const hi = [x, y, z].map((v) => quantile(near.map((i) => v[i]), 0.98));
  const centre = new THREE.Vector3((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2);
  return { centre, size: Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) || reach || 1 };
}

function quantile(values, q) {
  const sorted = Float32Array.from(values).sort();
  return sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? 0;
}
