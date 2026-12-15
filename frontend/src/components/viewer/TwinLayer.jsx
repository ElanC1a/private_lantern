import { Html, Line } from "@react-three/drei";
import { TWIN_STATUS, length } from "../../api/twin";

// The twin's objects in 3D, over the room's points (RoomViewer draws the points).
//
// `changes` (backend twin/schema.py ObjectChange) are in the before scan's coordinates; `view`
// (api/viewer.js displayTransform) maps those to the viewer's, the same way as the points.
// `state` "after" draws objects where they are now (gone ones as a dashed outline where they
// were); "before" where they were (new ones as a dashed outline). A moved object also gets a ghost
// box at its other place and an arrow between the two.
export default function TwinLayer({ changes, units, view, state, selected, onSelect, visible }) {
  return changes.map((change, i) => {
    if (!visible.has(change.status)) return null;
    const color = TWIN_STATUS[change.status]?.color ?? "#999";
    const isSelected = i === selected;
    const now = state === "after" ? change.after_centre ?? change.before_centre : change.before_centre ?? change.after_centre;
    const other = state === "after" ? change.before_centre : change.after_centre;
    if (!now || !change.size) return null;
    const ghost = (state === "after" && change.status === "removed") || (state === "before" && change.status === "added");
    const size = change.size.map((v) => v * view.scale);
    const select = (event) => {
      event.stopPropagation();
      onSelect(isSelected ? null : i);
    };
    const unchanged = change.status === "unchanged";
    return (
      <group key={i}>
        <Box centre={view(now)} size={size} color={color} opacity={isSelected ? 0.95 : unchanged ? 0.25 : 0.7} dashed={ghost} onClick={select} />
        {change.status === "moved" && other && (
          <>
            <Box centre={view(other)} size={size} color={color} opacity={0.3} dashed />
            <Line points={[lift(view(other)), lift(view(now))]} color={color} lineWidth={2.5} />
            <Arrowhead from={lift(view(other))} to={lift(view(now))} color={color} />
          </>
        )}
        {(isSelected || (!unchanged && visible.size < 4)) && (
          <Html position={[view(now)[0], view(now)[1] + size[1] / 2 + 0.25, view(now)[2]]} center>
            <div className="marker-label" style={{ borderColor: color }} onClick={select}>
              {caption(change, units)}
            </div>
          </Html>
        )}
      </group>
    );
  });
}

export function caption(change, units) {
  const parts = [`${capitalise(change.label)} · ${TWIN_STATUS[change.status]?.label ?? change.status}`];
  const moved = length(change, units);
  if (change.status === "moved" && moved) parts.push(moved);
  if (change.rotation_degrees != null && Math.abs(change.rotation_degrees) >= 5 && (change.status === "moved" || change.status === "rotated")) {
    parts.push(`${Math.round(Math.abs(change.rotation_degrees))}°`);
  }
  return parts.join(" · ");
}

export function capitalise(text) {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

function lift([x, y, z]) {
  return [x, y + 0.05, z];
}

function Box({ centre, size, color, opacity, dashed = false, onClick }) {
  return (
    <group position={centre}>
      <mesh onClick={onClick} onPointerOver={() => onClick && (document.body.style.cursor = "pointer")} onPointerOut={() => (document.body.style.cursor = "")}>
        <boxGeometry args={size} />
        <meshBasicMaterial color={color} transparent opacity={dashed ? 0.04 : opacity * 0.18} depthWrite={false} />
      </mesh>
      <Edges size={size} color={color} opacity={opacity} dashed={dashed} />
    </group>
  );
}

// The 12 edges of a box centred on the origin.
function Edges({ size, color, opacity, dashed }) {
  const [x, y, z] = size.map((v) => v / 2);
  const c = [
    [-x, -y, -z], [x, -y, -z], [x, -y, z], [-x, -y, z],
    [-x, y, -z], [x, y, -z], [x, y, z], [-x, y, z],
  ];
  const pairs = [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]];
  return pairs.map(([a, b], k) => (
    <Line key={k} points={[c[a], c[b]]} color={color} lineWidth={1.5} transparent opacity={opacity} dashed={dashed} dashSize={0.08} gapSize={0.06} />
  ));
}

function Arrowhead({ from, to, color }) {
  const dx = to[0] - from[0];
  const dz = to[2] - from[2];
  const angle = Math.atan2(dx, dz);
  return (
    <mesh position={to} rotation={[Math.PI / 2, 0, -angle]}>
      <coneGeometry args={[0.07, 0.2, 16]} />
      <meshBasicMaterial color={color} />
    </mesh>
  );
}
