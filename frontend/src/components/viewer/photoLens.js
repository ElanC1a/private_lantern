import * as THREE from "three";

// The view from a photo's camera, exactly as the photo shows the room: its pose and its lens,
// for a canvas the photo is drawn over `object-fit: contain` (ScanViewer.jsx .viewer-photo).
//
// A photo is a camera of GET /api/scans/{id}/cameras (backend/reconstruction/photos.py), placed
// in the viewer's frame by api/viewer.js: { position, rotation (columns: right, down, forward),
// width, height, focal: [fx, fy], principal_point?: [cx, cy] }. A model point X shows in the
// photo at pixel u = fx·x/z + cx, v = fy·y/z + cy with (x, y, z) = Rᵀ(X − position).
//
// A three.js field of view alone has square pixels and the principal point in the middle. Phone
// lenses come close, but not always: AR scans' focal lengths differ by up to 2% (bundle
// adjustment refines fx and fy on their own), which put the edge of the photo 3 px off the
// model. So the lens goes into the projection matrix itself (photoProjection).

// Where the camera is and which way it looks, as a three.js position and quaternion (three's
// cameras look down -z with +y up; the photo's camera looks down +z with +y down).
export function photoPose(photo) {
  const column = (k) => new THREE.Vector3(photo.rotation[0][k], photo.rotation[1][k], photo.rotation[2][k]);
  const quaternion = new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(column(0), column(1).negate(), column(2).negate()));
  return { position: new THREE.Vector3(...photo.position), quaternion };
}

// The projection of the photo's lens on a canvas of `width` x `height`, as the four entries of a
// three.js projection matrix that differ from camera to camera (row, column): x scale (0, 0),
// y scale (1, 1), x shift (0, 2), y shift (1, 2); and `fov`, the vertical field of view in
// degrees that a plain PerspectiveCamera would need for the same height (for the flight there).
export function photoProjection(photo, width, height) {
  const [fx, fy] = photo.focal;
  const [cx, cy] = photo.principal_point ?? [photo.width / 2, photo.height / 2];
  const scale = Math.min(width / photo.width, height / photo.height); // object-fit: contain
  const left = (width - scale * photo.width) / 2;
  const top = (height - scale * photo.height) / 2;
  // canvas pixel = (left + scale·u, top + scale·v); NDC x = 2·px/width − 1, y = 1 − 2·py/height
  const scaleY = (2 * scale * fy) / height;
  return {
    scaleX: (2 * scale * fx) / width,
    scaleY,
    shiftX: 1 - (2 * (left + scale * cx)) / width,
    shiftY: (2 * (top + scale * cy)) / height - 1,
    fov: THREE.MathUtils.radToDeg(2 * Math.atan(1 / scaleY)),
  };
}

// Puts `lens` (photoProjection) into the camera's projection matrix, blended by `amount` (0: the
// matrix as it is, 1: the photo's lens), and keeps its inverse (picking) in step. Call it after
// camera.updateProjectionMatrix(), which undoes it.
export function applyLens(camera, lens, amount = 1) {
  const m = camera.projectionMatrix.elements; // column-major: (row, column) is m[4·column + row]
  m[0] += (lens.scaleX - m[0]) * amount;
  m[5] += (lens.scaleY - m[5]) * amount;
  m[8] += (lens.shiftX - m[8]) * amount;
  m[9] += (lens.shiftY - m[9]) * amount;
  camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
}
