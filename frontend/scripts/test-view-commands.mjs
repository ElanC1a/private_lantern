// The 3D view's keys and buttons (src/components/viewer/viewCommands.js): which key asks for what
// in Orbit, Measure and Walk; the browser's own shortcuts and the Walk tool's keys are left alone;
// held keys move less per repeat; the buttons send the same commands as the keys; a turn or tilt
// goes the way it says from outside the room and standing in it; the bus reaches every listener.
//
//   node --test scripts/test-view-commands.mjs

import assert from "node:assert/strict";
import { test } from "node:test";
import { COMMANDS, REPEAT_SHARE, STEP, angleChange, createViewBus, keyCommand } from "../src/components/viewer/viewCommands.js";

const key = (k, more = {}) => ({ key: k, code: more.code ?? "", ...more });

test("Orbit: arrows turn and tilt, Shift and an arrow pans, + and − zoom, Home goes to the overview", () => {
  assert.deepEqual(keyCommand(key("ArrowLeft"), "orbit"), { kind: "turn", amount: -STEP.turn });
  assert.deepEqual(keyCommand(key("ArrowRight"), "orbit"), { kind: "turn", amount: STEP.turn });
  assert.deepEqual(keyCommand(key("ArrowUp"), "orbit"), { kind: "tilt", amount: STEP.tilt });
  assert.deepEqual(keyCommand(key("ArrowDown"), "orbit"), { kind: "tilt", amount: -STEP.tilt });
  assert.deepEqual(keyCommand(key("ArrowLeft", { shiftKey: true }), "orbit"), { kind: "pan", x: -STEP.pan, y: 0 });
  assert.deepEqual(keyCommand(key("ArrowUp", { shiftKey: true }), "orbit"), { kind: "pan", x: 0, y: STEP.pan });
  for (const plus of ["+", "="]) assert.deepEqual(keyCommand(key(plus), "orbit"), { kind: "zoom", amount: -STEP.zoom });
  for (const minus of ["-", "_"]) assert.deepEqual(keyCommand(key(minus), "orbit"), { kind: "zoom", amount: STEP.zoom });
  assert.deepEqual(keyCommand(key("Home"), "orbit"), { kind: "overview" });
  assert.equal(keyCommand(key("Enter"), "orbit"), null); // only Measure picks
});

test("the keys and the buttons are one set of commands", () => {
  assert.deepEqual(keyCommand(key("ArrowLeft"), "orbit"), COMMANDS.turnLeft);
  assert.deepEqual(keyCommand(key("ArrowRight"), "orbit"), COMMANDS.turnRight);
  assert.deepEqual(keyCommand(key("+"), "orbit"), COMMANDS.zoomIn);
  assert.deepEqual(keyCommand(key("-"), "orbit"), COMMANDS.zoomOut);
  assert.deepEqual(keyCommand(key("Home"), "orbit"), COMMANDS.overview);
  assert.deepEqual(keyCommand(key("Enter"), "measure"), COMMANDS.pick);
  // Walk's turn buttons are Q and E
  assert.deepEqual(keyCommand(key("q", { code: "KeyQ" }), "walk"), COMMANDS.turnLeft);
  assert.deepEqual(keyCommand(key("e", { code: "KeyE" }), "walk"), COMMANDS.turnRight);
});

test("Measure moves the view as Orbit does, and Enter picks the point under the crosshair", () => {
  for (const k of ["ArrowLeft", "ArrowUp", "+", "-", "Home"]) assert.deepEqual(keyCommand(key(k), "measure"), keyCommand(key(k), "orbit"));
  assert.deepEqual(keyCommand(key("Enter"), "measure"), { kind: "pick" });
  assert.equal(keyCommand(key("Enter", { repeat: true }), "measure"), null); // holding Enter picks once
});

test("Walk keeps its own keys: plain arrows walk; Q, E and Shift with an arrow turn and look", () => {
  for (const k of ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"]) assert.equal(keyCommand(key(k), "walk"), null);
  for (const code of ["KeyW", "KeyA", "KeyS", "KeyD"]) assert.equal(keyCommand(key(code.at(-1).toLowerCase(), { code }), "walk"), null);
  assert.deepEqual(keyCommand(key("ArrowLeft", { shiftKey: true }), "walk"), { kind: "turn", amount: -STEP.turn });
  assert.deepEqual(keyCommand(key("ArrowUp", { shiftKey: true }), "walk"), { kind: "tilt", amount: STEP.tilt });
  // Q and E by their place on the keyboard (event.code), as W A S D
  assert.deepEqual(keyCommand(key("a", { code: "KeyQ" }), "walk"), { kind: "turn", amount: -STEP.turn });
  // no zoom, pan or overview while standing in the room
  for (const k of ["+", "-", "Home"]) assert.equal(keyCommand(key(k), "walk"), null);
  assert.equal(keyCommand(key("q", { code: "KeyQ" }), "orbit"), null);
});

test("the browser's own shortcuts stay the browser's: Ctrl, Cmd or Alt with a key does nothing here", () => {
  for (const mod of ["ctrlKey", "metaKey", "altKey"]) {
    for (const k of ["+", "-", "ArrowLeft", "Home"]) assert.equal(keyCommand(key(k, { [mod]: true }), "orbit"), null, `${mod} ${k}`);
  }
  for (const k of ["Tab", "Escape", " ", "a", "End", "PageDown"]) assert.equal(keyCommand(key(k), "orbit"), null, k);
});

test("a held key moves a share of a press per repeat; Home does not repeat", () => {
  assert.deepEqual(keyCommand(key("ArrowRight", { repeat: true }), "orbit"), { kind: "turn", amount: STEP.turn * REPEAT_SHARE });
  assert.deepEqual(keyCommand(key("+", { repeat: true }), "orbit"), { kind: "zoom", amount: -STEP.zoom * REPEAT_SHARE });
  assert.deepEqual(keyCommand(key("ArrowDown", { shiftKey: true, repeat: true }), "orbit"), { kind: "pan", x: 0, y: -STEP.pan * REPEAT_SHARE });
  assert.equal(keyCommand(key("Home", { repeat: true }), "orbit"), null);
});

test("turning right goes round the room to the right from outside, and looks right standing in it", () => {
  // Outside: the eye goes round the turning point; its offset's angle grows to the right (theta
  // up, as three.js Spherical: a rotation about +y by +a moves the eye to its own right).
  assert.deepEqual(angleChange(COMMANDS.turnRight, false), { theta: STEP.turn, phi: 0 });
  // Standing: the eye stays, the way it looks turns right, so the offset turns the other way.
  assert.deepEqual(angleChange(COMMANDS.turnRight, true), { theta: -STEP.turn, phi: 0 });
  // Tilting up: from outside the eye rises (phi, the angle down from straight above, shrinks);
  // standing, you look up (the turning point rises above the eye: phi grows).
  assert.deepEqual(angleChange({ kind: "tilt", amount: 0.1 }, false), { theta: 0, phi: -0.1 });
  assert.deepEqual(angleChange({ kind: "tilt", amount: 0.1 }, true), { theta: 0, phi: 0.1 });
  assert.deepEqual(angleChange(COMMANDS.zoomIn, false), { theta: 0, phi: 0 });
});

test("the bus reaches every listener until it stops listening", () => {
  const bus = createViewBus();
  const a = [];
  const b = [];
  const stopA = bus.listen((c) => a.push(c.kind));
  bus.listen((c) => b.push(c.kind));
  bus.send(COMMANDS.zoomIn);
  stopA();
  bus.send(COMMANDS.pick);
  assert.deepEqual(a, ["zoom"]);
  assert.deepEqual(b, ["zoom", "pick"]);
});
