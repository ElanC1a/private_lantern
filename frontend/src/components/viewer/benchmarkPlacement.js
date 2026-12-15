import { Matrix4 } from "three";

function matrixFromRows(rows) {
  return new Matrix4().set(...rows.flat());
}

function similarityMatrix({ scale, rotation, translation }) {
  const rows = rotation.map((row, i) => [...row.map(x => scale * x), translation[i]]);
  return matrixFromRows([...rows, [0, 0, 0, 1]]);
}

function similarityFromMatrix(matrix) {
  const scale = Math.cbrt(matrix.determinant());
  const m = matrix.elements; // Three stores matrix elements column-first.
  return {
    scale,
    rotation: [0, 1, 2].map(row => [0, 1, 2].map(col => m[4 * col + row] / scale)),
    translation: m.slice(12, 15),
  };
}

// Predictions and truth boxes are already in room metres. Recover the fixed world→before
// map from the two saved placements of the SAME shipped after scan. This also works with
// benchmark results written before the 3D debug view existed.
export function benchmarkPlacement(shippedTransform, shippedRun, measuredRun, view) {
  const beforeFromWorld = similarityMatrix(shippedTransform)
    .multiply(matrixFromRows(shippedRun.after_to_world).invert());
  const afterToBefore = beforeFromWorld.clone().multiply(matrixFromRows(measuredRun.after_to_world));
  const viewFromBefore = new Matrix4().makeScale(view.scale, view.scale, view.scale);
  viewFromBefore.setPosition(...view.offset);
  return {
    afterToBefore: similarityFromMatrix(afterToBefore),
    viewFromWorld: viewFromBefore.multiply(beforeFromWorld),
  };
}
