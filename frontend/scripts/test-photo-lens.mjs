// The view from a photo's camera (src/components/viewer/photoLens.js) against the photo's own
// projection (backend/reconstruction/photos.py: u = fx·x/z + cx, v = fy·y/z + cy with
// (x, y, z) = Rᵀ(X − position)): a three.js camera set up with photoPose and photoProjection must
// put every model point on the canvas exactly where the photo, drawn `object-fit: contain` over
// it, shows that point. With fx ≠ fy and an off-centre principal point, which a field of view
// alone cannot express (the viewer drew AR scans' photo edges up to 3 px off the model).
//
//   node --test scripts/test-photo-lens.mjs

import assert from "node:assert/strict";
import { test } from "node:test";
import * as THREE from "three";
import { applyLens, photoPose, photoProjection } from "../src/components/viewer/photoLens.js";

// A camera looking along +x with its "down" along -y (an upright photo), turned a little.
const turn = new THREE.Matrix4().makeRotationY(0.3).multiply(new THREE.Matrix4().makeRotationX(-0.2));
const basis = [new THREE.Vector3(0, 0, 1), new THREE.Vector3(0, -1, 0), new THREE.Vector3(1, 0, 0)].map((v) => v.applyMatrix4(turn));
const rotation = [0, 1, 2].map((row) => basis.map((column) => column.getComponent(row))); // columns: right, down, forward

const photo = { position: [0.4, 1.5, -0.7], rotation, width: 288, height: 640, focal: [500.56, 490.03], principal_point: [150.5, 312.0] };

function inPhoto(point) {
  const d = [0, 1, 2].map((k) => point[k] - photo.position[k]);
  const [x, y, z] = [0, 1, 2].map((k) => rotation[0][k] * d[0] + rotation[1][k] * d[1] + rotation[2][k] * d[2]);
  return [photo.focal[0] * x / z + photo.principal_point[0], photo.focal[1] * y / z + photo.principal_point[1], z];
}

function onCanvas(point, width, height) {
  const camera = new THREE.PerspectiveCamera(50, width / height, 0.02, 200);
  const { position, quaternion } = photoPose(photo);
  camera.position.copy(position);
  camera.quaternion.copy(quaternion);
  const lens = photoProjection(photo, width, height);
  camera.fov = lens.fov;
  camera.updateProjectionMatrix();
  applyLens(camera, lens);
  camera.updateMatrixWorld();
  const ndc = new THREE.Vector3(...point).project(camera);
  return [(ndc.x + 1) / 2 * width, (1 - ndc.y) / 2 * height];
}

const points = [];
for (let i = 0; i < 50; i++) {
  // points in front of the camera, spread over the whole photo
  const [u, v, z] = [(i * 37) % 288, (i * 101) % 640, 0.8 + (i % 7) * 0.6];
  const x = (u - photo.principal_point[0]) / photo.focal[0] * z;
  const y = (v - photo.principal_point[1]) / photo.focal[1] * z;
  points.push([0, 1, 2].map((r) => photo.position[r] + rotation[r][0] * x + rotation[r][1] * y + rotation[r][2] * z));
}

for (const [label, width, height] of [["a canvas wider than the photo", 708, 800], ["a canvas narrower than the photo", 300, 900], ["the photo's shape", 288, 640]]) {
  test(`every point lands where the photo shows it, on ${label}`, () => {
    const scale = Math.min(width / photo.width, height / photo.height);
    const left = (width - scale * photo.width) / 2;
    const top = (height - scale * photo.height) / 2;
    for (const point of points) {
      const [u, v] = inPhoto(point);
      const [px, py] = onCanvas(point, width, height);
      assert.ok(Math.abs(px - (left + scale * u)) < 1e-6 && Math.abs(py - (top + scale * v)) < 1e-6,
        `${point}: canvas (${px.toFixed(2)}, ${py.toFixed(2)}), photo shows it at (${(left + scale * u).toFixed(2)}, ${(top + scale * v).toFixed(2)})`);
    }
  });
}

test("a photo without a principal point has it in the middle", () => {
  const lens = photoProjection({ ...photo, principal_point: undefined }, 708, 800);
  assert.ok(Math.abs(lens.shiftX) < 1e-12 && Math.abs(lens.shiftY) < 1e-12);
});

test("blending halfway moves the projection halfway, and the inverse follows", () => {
  const camera = new THREE.PerspectiveCamera(50, 708 / 800, 0.02, 200);
  const lens = photoProjection(photo, 708, 800);
  const before = camera.projectionMatrix.elements[0];
  applyLens(camera, lens, 0.5);
  assert.ok(Math.abs(camera.projectionMatrix.elements[0] - (before + lens.scaleX) / 2) < 1e-12);
  const identity = camera.projectionMatrix.clone().multiply(camera.projectionMatrixInverse);
  assert.ok(identity.elements.every((v, i) => Math.abs(v - (i % 5 === 0 ? 1 : 0)) < 1e-9));
});
