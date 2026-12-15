import assert from "node:assert/strict";
import test from "node:test";
import { Vector3 } from "three";
import { benchmarkPlacement } from "../src/components/viewer/benchmarkPlacement.js";
import { evidenceFor } from "../src/components/viewer/clusterEvidence.js";

test("the selected scan and the metric markers land in the same viewer frame", () => {
  const saved = { scale: 1, rotation: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], translation: [2, 0, -1] };
  const shipped = { after_to_world: [[0, 0, -2, 12], [0, 2, 0, 20], [2, 0, 0, -1], [0, 0, 0, 1]] };
  const measured = { after_to_world: [[1, 0, 0, 4], [0, 1, 0, 24], [0, 0, 1, -7], [0, 0, 0, 1]] };
  const { afterToBefore, viewFromWorld } = benchmarkPlacement(saved, shipped, measured, { scale: 3, offset: [-5, 0, 6] });
  // Raw after point (2, 0, 4) falls at (6, 24, -3) metres and at (1, 2, 2) in the before scan.
  const raw = [2, 0, 4];
  const placed = afterToBefore.rotation.map((row, i) =>
    afterToBefore.scale * row.reduce((sum, v, j) => sum + v * raw[j], 0) + afterToBefore.translation[i]);
  assert.deepEqual(placed, [1, 2, 2]);
  assert.deepEqual(new Vector3(6, 24, -3).applyMatrix4(viewFromWorld).toArray(), [-2, 6, 12]);
});

test("a moved prediction exposes partners from either endpoint and counts its own pair once", () => {
  const evidence = {
    before: [[[0, 0, 0]], [[4, 0, 0]]], after: [[[1, 0, 0]], [[5, 0, 0]]],
    sources: [{ before: 0, after: 0 }, { before: 1, after: null }, { before: null, after: 1 }],
    tested: [
      { before: 0, after: 0, decision: "paired" }, { before: 0, after: 1, decision: "shape" },
      { before: 1, after: 0, decision: "spread" },
    ],
  };
  const moved = evidenceFor(evidence, 0);
  assert.equal(moved.possible, 3);
  assert.deepEqual(moved.clusters.map(c => c.points), [evidence.before[0], evidence.after[0]]);
  assert.deepEqual(moved.partners.map(p => [p.side, p.id, p.decision]),
    [["after", 0, "paired"], ["after", 1, "shape"], ["before", 1, "spread"]]);
  assert.deepEqual(evidenceFor(evidence, 2).partners.map(p => p.points), [evidence.before[0]]);
  assert.equal(evidenceFor(undefined, 0), null);
});
