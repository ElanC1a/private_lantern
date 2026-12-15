import { useEffect, useMemo, useState } from "react";
import * as THREE from "three";
import { translate } from "../../i18n";

// A scan's surface mesh in the viewer (put it inside a <Canvas>): triangles coloured from the
// photos. Only the built-in examples have one (public/demo/<room>/{before,after}/surface.lsm): the
// server built them from depth estimated in every photo, a step since removed.
//
// `surface` = { url, linear: 3x3, translation: [x,y,z] }: the mesh file and the map from the scan's
// model coordinates into the viewer's (api/viewer.js), as for the points.
// The triangles face the space the cameras looked through, and back faces are not drawn: from
// outside, the walls and the ceiling turn their backs and the room shows like a doll's house;
// from inside, everything shows.
// `fallback` is drawn until the mesh is there, and stays if it cannot be loaded (RoomViewer passes
// the points): the view is never empty while the file downloads, nor after the download failed.
// `onTap({ point, normal })`, in the viewer's frame, when the mesh is tapped or clicked without
// dragging (RoomViewer walks there). `onStatus("loading" | "ready" | message)` reports the download.
const TAP_PIXELS = 8; // a press that moved further is a drag (looking around), not a tap

export default function SurfaceLayer({ surface, fallback = null, onTap, onStatus }) {
  const [loaded, setLoaded] = useState(null); // { url, geometry }: the newest mesh unpacked here

  useEffect(() => {
    let cancelled = false;
    if (meshes.get(surface.url)?.geometry) return void onStatus?.("ready"); // kept: drawn at once
    onStatus?.("loading");
    loadSurface(surface.url).then(
      (geometry) => {
        if (cancelled) return;
        setLoaded({ url: surface.url, geometry });
        onStatus?.("ready");
      },
      (err) => !cancelled && onStatus?.(err.message),
    );
    return () => {
      cancelled = true;
    };
  }, [surface]); // not onStatus: a new callback from the page must not download again

  const matrix = useMemo(() => {
    const [a, b, c] = surface.linear;
    const t = surface.translation;
    return new THREE.Matrix4().set(a[0], a[1], a[2], t[0], b[0], b[1], b[2], t[1], c[0], c[1], c[2], t[2], 0, 0, 0, 1);
  }, [surface]);

  const material = useMemo(() => new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.FrontSide }), []); // the photos already hold the light
  useEffect(() => () => material.dispose(), [material]);

  // This surface's mesh: the one unpacked here, or one kept from before (switching back to it).
  const geometry = loaded?.url === surface.url ? loaded.geometry : (meshes.get(surface.url)?.geometry ?? null);
  if (!geometry) return fallback;
  return (
    <group matrix={matrix} matrixAutoUpdate={false}>
      <mesh
        geometry={geometry}
        material={material}
        onClick={(e) => {
          if (!onTap || e.delta > TAP_PIXELS || !e.face) return;
          e.stopPropagation();
          const normal = e.face.normal.clone().transformDirection(e.object.matrixWorld);
          onTap({ point: e.point.clone(), normal });
        }}
      />
    </group>
  );
}

// The meshes downloaded and unpacked, by URL, the newest last: { promise, geometry once there }.
// Switching between Points and Surface, or between before and after, draws a kept mesh at once
// instead of downloading and unpacking it again (the largest example takes ~80 ms to unpack on a
// laptop, a 2-million-vertex mesh ~650 ms). Two are kept, a room's before and after; an older one
// is let go with its GPU buffers (were it still drawn, three.js would upload them again). A failed
// load is not kept, so the next try asks again.
const meshes = new Map();
const KEEP = 2;

function loadSurface(url) {
  const known = meshes.get(url);
  if (known) {
    meshes.delete(url); // now the newest
    meshes.set(url, known);
    return known.promise;
  }
  const entry = {};
  entry.promise = fetch(url)
    .catch(() => Promise.reject(new Error(translate("viewer.surface.downloadFailed"))))
    .then((res) => (res.ok ? res.arrayBuffer() : Promise.reject(new Error(`HTTP ${res.status}`))))
    .then(decodeSurface)
    .then((geometry) => (entry.geometry = geometry));
  entry.promise.catch(() => meshes.get(url) === entry && meshes.delete(url));
  meshes.set(url, entry);
  for (const [old, kept] of meshes) {
    if (meshes.size <= KEEP) break;
    meshes.delete(old);
    kept.promise.then((geometry) => geometry.dispose(), () => {});
  }
  return entry.promise;
}

// A surface.lsm file as a BufferGeometry. Little-endian, the whole file gzipped:
//   offset 0   4 bytes   "LSM1"
//          4   uint32    N, number of vertices
//          8   uint32    M, number of triangles
//         12   float32   lo[3], hi[3]: box of the vertices
//         36   uint16    N each: x, y, z (in the box: lo + v / 65535 * (hi - lo))
//              uint8     N each: r, g, b (sRGB)
//              uint32    M x 3: vertex indices, counter-clockwise seen from the free side
export async function decodeSurface(buffer) {
  const stream = new Blob([buffer]).stream().pipeThrough(new DecompressionStream("gzip"));
  // A broken gzip stream rejects with the browser's "Failed to fetch" (Chrome), which would blame
  // the connection: say what it is.
  const bytes = new Uint8Array(await new Response(stream).arrayBuffer().catch(() => Promise.reject(new Error(translate("viewer.surface.damaged")))));
  if (bytes.length < 36 || String.fromCharCode(...bytes.subarray(0, 4)) !== "LSM1") throw new Error(translate("viewer.surface.notMesh"));
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const n = view.getUint32(4, true);
  const m = view.getUint32(8, true);
  if (bytes.length < 36 + 9 * n + 12 * m) throw new Error(translate("viewer.surface.damaged")); // cut short
  const box = Array.from({ length: 6 }, (_, k) => view.getFloat32(12 + 4 * k, true));

  const positions = new Float32Array(3 * n);
  let at = 36;
  for (let k = 0; k < 3; k++, at += 2 * n) {
    const span = box[3 + k] - box[k];
    for (let i = 0; i < n; i++) positions[3 * i + k] = box[k] + (view.getUint16(at + 2 * i, true) / 65535) * span;
  }
  // Colours are sRGB; three.js wants linear values in the colour attribute.
  const toLinear = Float32Array.from({ length: 256 }, (_, v) => new THREE.Color().setRGB(v / 255, 0, 0, THREE.SRGBColorSpace).r);
  const colors = new Float32Array(3 * n);
  for (let k = 0; k < 3; k++, at += n) for (let i = 0; i < n; i++) colors[3 * i + k] = toLinear[bytes[at + i]];
  const index = new Uint32Array(bytes.slice(at, at + 12 * m).buffer); // copied: aligned for Uint32Array

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  geometry.setIndex(new THREE.BufferAttribute(index, 1));
  geometry.computeBoundingSphere();
  return geometry;
}
