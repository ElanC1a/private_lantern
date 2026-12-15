import assert from "node:assert/strict";
import { test } from "node:test";
import { scorePredictions } from "../src/components/viewer/benchmarkScoring.js";

const at = x => [x, 0, 0];
const move = (label, before, after) => ({
  label, kind: "moved", previous_position: at(before), position: at(after), size: [0.4, 0.4, 0.4],
});
const endpoint = (kind, x) => ({ kind, position: at(x) });
const missing = x => endpoint("missing", x);
const added = x => endpoint("new", x);
const counts = score => [score.hits, score.falseAlarms, score.missed, score.splitCount, score.partialCount];

test("a split move counts once when moved reports are optional", () => {
  const events = [move("chair", 0, 2)];
  const predictions = [missing(0), added(2), added(2)];
  assert.deepEqual(counts(scorePredictions(events, predictions, null, true)), [0, 3, ["chair"], 0, 0]);
  const score = scorePredictions(events, predictions, null, false);
  assert.deepEqual(counts(score), [1, 1, [], 1, 0]);
  assert.deepEqual(score.byLabel.get("chair").indices, [0, 1]);
});

test("one correct endpoint earns partial credit when its counterpart is withheld, absent or distant", () => {
  const events = [move("chair", 0, 2)];
  const withheld = scorePredictions(events, [missing(0), added(2)], [null, "uncertain"], false);
  assert.deepEqual(counts(withheld), [0, 0, [], 0, 1]);
  assert.equal(withheld.byIndex.get(0).partial, true);
  assert.equal(withheld.byIndex.has(1), false);
  assert.deepEqual(counts(scorePredictions(events, [missing(0), added(2)], [null, "uncertain"], true)),
    [0, 1, ["chair"], 0, 0]);
  assert.deepEqual(counts(scorePredictions(events, [added(2)], null, false)), [0, 0, [], 0, 1]);
  assert.deepEqual(counts(scorePredictions(events, [missing(0), added(3)], null, false)), [0, 1, [], 0, 1]);
  assert.deepEqual(counts(scorePredictions(events, [missing(2), added(0)], null, false)), [0, 2, ["chair"], 0, 0]);
});

test("a central point wins over another marker inside the same moved object's bounds", () => {
  const chair = { ...move("chair", 0, 2), size: [0.4, 1, 0.4] };
  const floor = { kind: "new", position: [2, -0.49, 0] };
  const score = scorePredictions([chair], [missing(0), floor, added(2)], null, false);
  assert.deepEqual(score.byLabel.get("chair").indices, [0, 2]);
  assert.equal(score.falseAlarms, 1);
});

test("correctly typed reports take priority over split move credit", () => {
  const events = [move("chair", 0, 2)];
  const exact = { kind: "moved", previous_position: at(0), position: at(2) };
  const predictions = [missing(0), added(2), exact];
  assert.deepEqual(counts(scorePredictions(events, predictions, null, false)), [1, 2, [], 0, 0]);
  const crate = { label: "crate", kind: "new", position: at(2), size: [0.4, 0.4, 0.4] };
  const score = scorePredictions([...events, crate], predictions.slice(0, 2), null, false);
  assert.deepEqual(counts(score), [1, 0, [], 0, 1]);
  assert.equal(score.byIndex.get(1).label, "crate");
});

test("nearby moves cannot share a marker, and alternate endpoints can resolve overlap", () => {
  const events = [move("first", 0, 2), move("second", 0.5, 2.5)];
  const shared = [missing(0.25), added(2.25), added(2.6)];
  const score = scorePredictions(events, shared, null, false);
  assert.deepEqual(counts(score), [1, 0, [], 1, 1]);
  assert.equal(score.byIndex.size, 3);

  const alternate = scorePredictions(events, [...shared, missing(-0.1)], null, false);
  assert.deepEqual(counts(alternate), [2, 0, [], 2, 0]);
  assert.deepEqual(alternate.byLabel.get("first").indices, [3, 1]);
  assert.deepEqual(alternate.byLabel.get("second").indices, [0, 2]);
});

test("two shared endpoints earn a full match before being split between moves", () => {
  const events = [move("first", 0, 2), move("second", 0.5, 2.5)];
  const score = scorePredictions(events, [missing(0.1), added(2.4)], null, false);
  assert.equal(score.hits, 1);
  assert.equal(score.splitCount, 1);
  assert.equal(score.partialCount, 0);
  assert.equal(score.missed.length, 1);
});
