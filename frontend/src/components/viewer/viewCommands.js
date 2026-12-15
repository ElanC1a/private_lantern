// The 3D view's commands: one set for the keyboard and the buttons over the view, kept apart from
// three.js and React so `node --test scripts/test-view-commands.mjs` can check them.
//
// A command is a plain object:
//   { kind: "turn", amount }     radians; positive: to the right
//   { kind: "tilt", amount }     radians; positive: up
//   { kind: "zoom", amount }     ln(distance); negative: closer (as momentum.js)
//   { kind: "pan", x, y }        shares of the distance to the turning point; positive: right, up
//   { kind: "overview" }         back above the room, as at the start
//   { kind: "pick" }             Measure: the point under the crosshair in the middle of the view
// "You" move: in Orbit, turning right takes you round the room to the right and tilting up takes
// you higher (looking down more); standing in the room (Walk, or close up), turning right looks
// to the right and tilting up looks up. Momentum.jsx moves the view, with the same glide as the
// wheel; RoomViewer's Measure picks.

// One press of a key or a button. Holding a key down repeats it (the system's key repeat, about
// 30 a second): each repeat moves REPEAT_SHARE of a press, so holding turns smoothly instead of
// spinning.
export const STEP = {
  turn: Math.PI / 12, // 15°
  tilt: Math.PI / 24, // 7.5°
  zoom: Math.log(1.3), // 30% closer, about two wheel notches
  pan: 0.12, // an eighth of the way to the turning point
};
export const REPEAT_SHARE = 0.2;

// What the buttons send (ViewButtons.jsx, the walking pad).
export const COMMANDS = {
  turnLeft: { kind: "turn", amount: -STEP.turn },
  turnRight: { kind: "turn", amount: STEP.turn },
  zoomIn: { kind: "zoom", amount: -STEP.zoom },
  zoomOut: { kind: "zoom", amount: STEP.zoom },
  overview: { kind: "overview" },
  pick: { kind: "pick" },
};

const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };

// The command a key press on the focused 3D view asks for, or null (the key is not the view's:
// the page, the browser or the Walk tool's own keys keep it). `tool` is "orbit", "walk" or
// "measure". With Ctrl, Cmd or Alt held, nothing: Ctrl and + is the browser's own zoom.
//   ← →          turn                 (Walk: the arrows walk; Q E or Shift ← → turn)
//   ↑ ↓          tilt                 (Walk: Shift ↑ ↓ look up and down)
//   + −          zoom                 (not in Walk: you stand in the room)
//   Shift arrows pan                  (not in Walk)
//   Home         overview             (not in Walk: leaving Walk goes back above)
//   Enter        Measure: pick the point under the crosshair
export function keyCommand({ key, code, shiftKey = false, ctrlKey = false, metaKey = false, altKey = false, repeat = false }, tool = "orbit") {
  if (ctrlKey || metaKey || altKey) return null;
  const share = repeat ? REPEAT_SHARE : 1;
  const walking = tool === "walk";
  const arrow = ARROWS[key];
  if (arrow) {
    const [x, y] = arrow;
    if (walking) {
      if (!shiftKey) return null; // walking (ScanViewer WALK_KEYS)
      return x ? { kind: "turn", amount: x * STEP.turn * share } : { kind: "tilt", amount: y * STEP.tilt * share };
    }
    if (shiftKey) return { kind: "pan", x: x * STEP.pan * share, y: y * STEP.pan * share };
    return x ? { kind: "turn", amount: x * STEP.turn * share } : { kind: "tilt", amount: y * STEP.tilt * share };
  }
  if (walking && (code === "KeyQ" || code === "KeyE")) return { kind: "turn", amount: (code === "KeyE" ? 1 : -1) * STEP.turn * share };
  if (!walking && (key === "+" || key === "=")) return { kind: "zoom", amount: -STEP.zoom * share };
  if (!walking && (key === "-" || key === "_")) return { kind: "zoom", amount: STEP.zoom * share };
  if (!walking && key === "Home" && !repeat) return COMMANDS.overview;
  if (tool === "measure" && key === "Enter" && !repeat) return COMMANDS.pick;
  return null;
}

// Where the commands go: the page sends, the parts inside the 3D view (Momentum, Measure) listen.
// Without a redraw of the page per key press, so holding a key stays smooth.
export function createViewBus() {
  const listeners = new Set();
  return {
    send(command) {
      for (const listener of listeners) listener(command);
    },
    listen(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

// Standing in the room (the turning point is just ahead of the eye: Walk, a tap on the surface,
// or zoomed right in), turning and tilting pivot on the eye: you look around. Further out, they
// take you round the turning point.
export const FIRST_PERSON_DISTANCE = 0.5;

// How a turn or tilt changes the angles of the view's offset from its turning point (OrbitControls'
// spherical coordinates: theta round the vertical, phi down from straight above), for someone
// standing in the room (`firstPerson`) or looking at it from outside. Outside, turning right moves
// the eye to the right round the room (theta up) and tilting up raises it (phi down); standing,
// the eye stays and the direction it looks in turns, which is the other way round for the offset.
export function angleChange(command, firstPerson) {
  const sign = firstPerson ? -1 : 1;
  if (command.kind === "turn") return { theta: sign * command.amount, phi: 0 };
  if (command.kind === "tilt") return { theta: 0, phi: -sign * command.amount };
  return { theta: 0, phi: 0 };
}
