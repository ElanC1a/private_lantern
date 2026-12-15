// The 3D view's zoom glide (src/components/viewer/momentum.js): a wheel notch eases in and out
// and lands exactly on its goal, never past it, in the same time at any frame rate; notches add
// up; a released pinch runs out without coming back; the limits are approached softly; page and
// line wheel deltas are scaled; OrbitControls' damping lasts as long at 30, 60 and 120 fps.
//
//   node --test scripts/test-momentum.mjs

import assert from "node:assert/strict";
import { test } from "node:test";
import { CALM_OMEGA, MAX_DISTANCE, OMEGA, WHEEL_PER_PX, dampingFor, moving, newGlide, push, release, releaseSpeed, step, wheelAmount } from "../src/components/viewer/momentum.js";

// Runs a glide at `fps` until it stops; returns [[seconds, ln(distance) moved so far]].
function run(glide, fps, seconds = 3) {
  const out = [[0, 0]];
  let x = 0;
  for (let i = 1; i <= fps * seconds && (moving(glide) || i === 1); i++) {
    x += step(glide, 1 / fps);
    out.push([i / fps, x]);
  }
  return out;
}
const at = (curve, t) => curve.find(([s]) => s >= t - 1e-9)?.[1] ?? curve.at(-1)[1];

test("a wheel notch eases in, eases out, lands on its goal and never passes it", () => {
  const glide = newGlide();
  const amount = wheelAmount({ deltaY: -100 }); // a notch in
  assert.ok(Math.abs(amount - -100 * WHEEL_PER_PX) < 1e-12);
  push(glide, amount, Math.log(10));
  const curve = run(glide, 60);
  const steps = curve.slice(1).map(([, x], i) => x - curve[i][1]);
  assert.ok(Math.abs(curve.at(-1)[1] - amount) < 1e-12, "lands exactly");
  for (const [, x] of curve) assert.ok(x >= amount - 1e-12 && x <= 1e-12, "never past the goal, never backwards");
  // fade in: the first frame moves less than the second; fade out: the last steps are tiny
  assert.ok(Math.abs(steps[0]) < Math.abs(steps[1]));
  const peak = steps.reduce((best, s, i) => (Math.abs(s) > Math.abs(steps[best]) ? i : best), 0);
  assert.ok(peak >= 2 && peak <= 6, `the speed peaks after a few frames (frame ${peak})`);
  assert.ok(Math.abs(steps.at(-1)) < Math.abs(steps[peak]) / 50);
  // 95% there within ~0.3 s, 99% within ~0.42 s; the last bits (under 0.05% of the distance) by 0.7 s
  assert.ok(Math.abs(at(curve, 0.3) / amount) > 0.95);
  assert.ok(Math.abs(at(curve, 0.42) / amount) > 0.99);
  assert.ok(curve.at(-1)[0] < 0.7, `stops after ${curve.at(-1)[0]} s`);
});

test("the same glide at 30, 60 and 120 frames a second", () => {
  const curves = [30, 60, 120].map((fps) => {
    const glide = newGlide();
    push(glide, 0.2, 0);
    return run(glide, fps);
  });
  for (const t of [0.1, 0.2, 0.3, 0.5]) {
    const values = curves.map((c) => at(c, t));
    assert.ok(Math.max(...values) - Math.min(...values) < 1e-9, `t=${t}: ${values}`);
  }
});

test("quick notches add up and build speed; a reverse notch does not overshoot", () => {
  const glide = newGlide();
  let x = 0;
  let fastest = 0;
  for (let i = 0; i < 3; i++) {
    push(glide, 0.16, x);
    for (let f = 0; f < 4; f++) x += step(glide, 1 / 60); // notches 4 frames apart
    fastest = Math.max(fastest, glide.speed);
  }
  const single = newGlide();
  push(single, 0.16, 0);
  let peak = 0;
  for (let f = 0; f < 60; f++) {
    step(single, 1 / 60);
    peak = Math.max(peak, single.speed);
  }
  assert.ok(fastest > 1.5 * peak, "three quick notches go faster than one");
  push(glide, -0.16, x); // and one back while still moving out
  const goal = x + glide.left;
  let max = x;
  while (moving(glide)) {
    x += step(glide, 1 / 60);
    max = Math.max(max, x);
  }
  assert.ok(Math.abs(x - goal) < 1e-12);
  assert.ok(Math.abs(x - 0.32) < 1e-9, "three out, one in: two notches out in all");
  assert.ok(max <= Math.max(goal, x) + 0.16 + 1e-9);
});

test("a released pinch runs out without coming back", () => {
  const glide = newGlide();
  release(glide, -4, Math.log(10)); // fingers spreading: closer, 4 ln/s
  const curve = run(glide, 60);
  for (let i = 1; i < curve.length; i++) assert.ok(curve[i][1] <= curve[i - 1][1] + 1e-12, "always the same way");
  assert.ok(Math.abs(curve.at(-1)[1] - (-4 * 0.5) / OMEGA) < 1e-9, "half the speed / omega further");
  const fast = newGlide();
  release(fast, 100, 0);
  assert.ok(Math.abs(run(fast, 60).at(-1)[1] - 3 / OMEGA) < 1e-9, "capped");
  assert.ok(Math.abs(curve[1][1] - curve[0][1]) > Math.abs(curve[2][1] - curve[1][1]), "fastest at once, then slower");
  const calm = newGlide();
  calm.omega = CALM_OMEGA;
  release(calm, -4, Math.log(10));
  assert.ok(Math.abs(run(calm, 60).at(-1)[1]) < Math.abs(curve.at(-1)[1]) / 2, "less motion: a shorter glide");
});

test("the limits are approached softly and never passed", () => {
  const glide = newGlide();
  const now = Math.log(MAX_DISTANCE) - 0.05;
  for (let i = 0; i < 5; i++) push(glide, 0.16, now);
  assert.ok(Math.abs(now + glide.left - Math.log(MAX_DISTANCE)) < 1e-12);
  const curve = run(glide, 60);
  assert.ok(Math.max(...curve.map(([, x]) => now + x)) <= Math.log(MAX_DISTANCE) + 1e-12);
  // already past a limit (an old view): not further out, but not pulled in either
  const outside = newGlide();
  push(outside, 0.16, Math.log(MAX_DISTANCE) + 1);
  assert.equal(outside.left, 0);
});

test("wheel deltas in lines and pages; huge deltas capped; a trackpad pinch is stronger", () => {
  assert.ok(Math.abs(wheelAmount({ deltaY: 3, deltaMode: 1 }) - wheelAmount({ deltaY: 100 })) < 1e-12); // a Firefox notch
  assert.ok(wheelAmount({ deltaY: 1, deltaMode: 2 }) > wheelAmount({ deltaY: 100 }));
  assert.equal(wheelAmount({ deltaY: 5000 }), wheelAmount({ deltaY: 300 }));
  assert.ok(wheelAmount({ deltaY: 2, ctrlKey: true }) > 5 * wheelAmount({ deltaY: 2 }));
});

test("release speed from the last moments of a gesture", () => {
  const samples = [[0, 0], [16, -0.05], [32, -0.1], [48, -0.15], [64, -0.2]];
  assert.ok(Math.abs(releaseSpeed(samples, 70) - -0.2 / 0.064) < 1e-9);
  assert.equal(releaseSpeed(samples, 200), 0, "the fingers had stopped before letting go");
  assert.equal(releaseSpeed([[0, 0]], 5), 0);
});

test("OrbitControls' damping lasts as long at any frame rate", () => {
  // what is left of a turn after 0.5 s
  const left = (fps, calm) => {
    let rest = 1;
    for (let i = 0; i < fps / 2; i++) rest *= 1 - dampingFor(1 / fps, calm);
    return rest;
  };
  assert.ok(Math.abs(dampingFor(1 / 60) - 0.05) < 1e-12, "drei's default at 60 fps");
  for (const fps of [30, 120, 144]) assert.ok(Math.abs(left(fps) - left(60)) < 1e-9);
  assert.ok(left(60, true) < left(60) / 100, "less motion: it stops much sooner");
});
