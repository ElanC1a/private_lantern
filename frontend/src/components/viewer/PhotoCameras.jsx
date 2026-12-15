import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { reducedMotion } from "../../utils/motion";
import { applyLens, photoPose, photoProjection } from "./photoLens";

// The frames of a scan, where they were taken (from GET /api/scans/{id}/cameras, placed by
// api/viewer.js). Each camera is drawn as a small pyramid pointing the way it looked; clicking
// one calls `onPick(index)`. Pass `hidden` to keep them out of a photo.
//
// A camera is { name, url, position: [x,y,z], rotation: 3x3 (columns: right, down, forward),
//               width, height, focal: [fx, fy], principal_point: [cx, cy] }.
const DEPTH = 0.28; // pyramid length, in viewer units (the room is about 7 wide)
const COLOUR = "#ffb020";

export function CameraMarkers({ cameras, active, onPick }) {
  const [hovered, setHovered] = useState(null);
  const lines = useMemo(() => frustumGeometry(cameras), [cameras]);
  const highlight = useMemo(() => {
    const i = hovered ?? active;
    return i == null || !cameras[i] ? null : frustumGeometry([cameras[i]]);
  }, [cameras, hovered, active]);
  const targets = useRef(null);
  useEffect(() => () => lines.dispose(), [lines]);
  useEffect(() => () => highlight?.dispose(), [highlight]);

  // Invisible balls a bit in front of each camera: easier to hit than thin lines.
  useEffect(() => {
    const mesh = targets.current;
    if (!mesh) return;
    const m = new THREE.Matrix4();
    cameras.forEach((c, i) => {
      const forward = column(c.rotation, 2);
      m.makeTranslation(c.position[0] + forward[0] * DEPTH * 0.6, c.position[1] + forward[1] * DEPTH * 0.6, c.position[2] + forward[2] * DEPTH * 0.6);
      mesh.setMatrixAt(i, m);
    });
    mesh.instanceMatrix.needsUpdate = true;
    mesh.computeBoundingSphere();
  }, [cameras]);

  return (
    <group>
      <lineSegments geometry={lines}>
        <lineBasicMaterial color={COLOUR} transparent opacity={0.55} />
      </lineSegments>
      {highlight && (
        <lineSegments geometry={highlight}>
          <lineBasicMaterial color="#ffffff" />
        </lineSegments>
      )}
      <instancedMesh
        ref={targets}
        args={[undefined, undefined, cameras.length]}
        onPointerMove={(e) => {
          e.stopPropagation();
          setHovered(e.instanceId);
          document.body.style.cursor = "pointer";
        }}
        onPointerOut={() => {
          setHovered(null);
          document.body.style.cursor = "";
        }}
        onClick={(e) => {
          e.stopPropagation();
          onPick(e.instanceId);
        }}
      >
        <sphereGeometry args={[DEPTH * 0.45, 8, 8]} />
        <meshBasicMaterial transparent opacity={0} depthWrite={false} />
      </instancedMesh>
    </group>
  );
}

// Moves the view into a photo's camera: same place, same direction, and the photo's lens (focal
// lengths and principal point, see photoLens.js), so the 3D view lines up with the photo drawn
// `object-fit: contain` over the canvas. Calls `onArrive` when there. With `photo` null again, it widens back to `fov` and gives the view
// back to the orbit controls, turning around a point in front of where the photo was taken.
const FLY_MS = 900;

export function PhotoRig({ photo, fov = 50, onArrive }) {
  const camera = useThree((state) => state.camera);
  const controls = useThree((state) => state.controls);
  const size = useThree((state) => state.size);
  const flight = useRef(null);
  const lens = useRef(null); // the open photo's lens (photoProjection), held while it is open
  const arrive = useRef(onArrive);
  arrive.current = onArrive;

  useEffect(() => {
    if (!controls) return;
    const from = { position: camera.position.clone(), quaternion: camera.quaternion.clone(), fov: camera.fov };
    if (photo) {
      controls.enabled = false;
      const projection = photoProjection(photo, size.width, size.height);
      lens.current = null;
      flight.current = { from, to: { ...photoPose(photo), fov: projection.fov }, lens: projection, start: performance.now(),
        done: () => ((lens.current = projection), arrive.current?.()) };
    } else if (!controls.enabled) {
      lens.current = null;
      const ahead = new THREE.Vector3(0, 0, -2.5).applyQuaternion(camera.quaternion).add(camera.position);
      flight.current = {
        from,
        to: { ...from, fov },
        start: performance.now(),
        done: () => {
          controls.target.copy(ahead);
          controls.enabled = true;
          controls.update();
        },
      };
    }
  }, [photo, camera, controls, size, fov]);

  useFrame(() => {
    const f = flight.current;
    if (!f) {
      // In the photo: keep its lens, which anything that updates the projection (a resize) undoes.
      if (lens.current) {
        camera.updateProjectionMatrix();
        applyLens(camera, lens.current);
      }
      return;
    }
    // Less motion asked for: no flight, the view is there at once (the photo still fades in).
    const t = reducedMotion() ? 1 : Math.min(1, (performance.now() - f.start) / FLY_MS);
    const e = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2; // ease in and out
    camera.position.lerpVectors(f.from.position, f.to.position, e);
    camera.quaternion.slerpQuaternions(f.from.quaternion, f.to.quaternion, e);
    camera.fov = THREE.MathUtils.lerp(f.from.fov, f.to.fov, e);
    camera.updateProjectionMatrix();
    if (f.lens) applyLens(camera, f.lens, e);
    if (t === 1) {
      flight.current = null;
      f.done();
    }
  });

  return null;
}

function frustumGeometry(cameras) {
  const vertices = [];
  for (const c of cameras) {
    const [right, down, forward] = [0, 1, 2].map((k) => column(c.rotation, k));
    const sx = c.width / 2 / c.focal[0];
    const sy = c.height / 2 / c.focal[1];
    const corner = (a, b) => [0, 1, 2].map((k) => c.position[k] + DEPTH * (forward[k] + a * sx * right[k] + b * sy * down[k]));
    const corners = [corner(-1, -1), corner(1, -1), corner(1, 1), corner(-1, 1)];
    for (let i = 0; i < 4; i++) vertices.push(...c.position, ...corners[i], ...corners[i], ...corners[(i + 1) % 4]);
    vertices.push(...corner(-0.4, -1), ...corner(0, -1.5), ...corner(0, -1.5), ...corner(0.4, -1)); // a roof: which way is up
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(vertices, 3));
  return g;
}

const column = (m, k) => [m[0][k], m[1][k], m[2][k]];
