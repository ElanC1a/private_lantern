import { Billboard, Html, Line } from "@react-three/drei";
import { useFrame } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import { useT, changeName } from "../../i18n";
import { liteMode, reducedMotion } from "../../utils/motion";
import { CHANGE_COLORS, CHANGE_SHAPES } from "./changeColors";

const MARKER_HEIGHT = 1.4; // markers float above the object so they are not hidden inside it
const RING_RADIUS = 0.085; // a missing object's ring (its tube is 0.032 thick)
const KIND_WORD = { moved: "change.movedLower", missing: "change.missingLower", new: "change.newLower" }; // keys of i18n/en.js

// One marker per change, its shape and colour by kind (changeColors.js): new a ball, missing a
// ring that always faces the viewer, moved a diamond. Moved objects also get a line from where
// they were to where they are. `selected` is the index of the highlighted change (or null). An
// uncertain change (made mostly of points the scan guessed) gets a smaller, fainter marker.
// A click anywhere on an invisible ball round the marker selects it, so the thin ring is as easy
// to hit as the others.
export default function ChangeMarkers({ changes, selected, onSelect }) {
  const pulse = useSelectPulse(selected);
  const t = useT();
  return changes.map((change, i) => {
    const color = CHANGE_COLORS[change.kind];
    const [x, , z] = change.position;
    const isSelected = i === selected;
    const scale = (isSelected ? 1.45 : 1) * (change.uncertain ? 0.7 : 1);

    return (
      <group key={i}>
        {/* vertical stick from the floor up to the marker (to the bottom of a ring, not across it) */}
        <Line points={[[x, 0, z], [x, MARKER_HEIGHT - (CHANGE_SHAPES[change.kind] === "ring" ? RING_RADIUS * scale : 0), z]]} color={color} lineWidth={1.5} dashed={change.uncertain} dashSize={0.08} gapSize={0.06} />

        <group
          position={[x, MARKER_HEIGHT, z]}
          scale={scale}
          onClick={(event) => {
            event.stopPropagation();
            onSelect(isSelected ? null : i);
          }}
          onPointerOver={() => (document.body.style.cursor = "pointer")}
          onPointerOut={() => (document.body.style.cursor = "")}
        >
          <group ref={isSelected ? pulse : undefined}>
            <mesh>
              <sphereGeometry args={[0.16, 12, 8]} />
              <meshBasicMaterial transparent opacity={0} depthWrite={false} />
            </mesh>
            <MarkerShape shape={CHANGE_SHAPES[change.kind]} color={color} uncertain={change.uncertain} />
          </group>
        </group>

        {change.kind === "moved" && change.previous_position && (
          <>
            <Line
              points={[
                [change.previous_position[0], 0.05, change.previous_position[2]],
                [x, 0.05, z],
              ]}
              color={color}
              lineWidth={2}
              dashed
              dashSize={0.15}
              gapSize={0.1}
            />
            {/* ghost ring where the object used to stand */}
            <mesh position={[change.previous_position[0], 0.03, change.previous_position[2]]} rotation={[-Math.PI / 2, 0, 0]}>
              <ringGeometry args={[0.15, 0.22, 32]} />
              <meshBasicMaterial color={color} transparent opacity={0.7} />
            </mesh>
          </>
        )}

        {isSelected && (
          <Html position={[x, MARKER_HEIGHT + 0.35, z]} center>
            {/* grows out of the marker (motion.css .marker-label) */}
            <div className="marker-label" style={{ borderColor: color }}>
              {changeName(change.label) ?? t("viewer.object")} · {KIND_WORD[change.kind] ? t(KIND_WORD[change.kind]) : change.kind}
              {change.uncertain && ` · ${t("viewer.uncertain")}`}
            </div>
          </Html>
        )}
      </group>
    );
  });
}

// A marker's head, about 0.22 across at scale 1.
function MarkerShape({ shape, color, uncertain }) {
  const material = <meshBasicMaterial color={color} transparent={uncertain} opacity={uncertain ? 0.5 : 1} />;
  if (shape === "ring") {
    return (
      <Billboard>
        <mesh>
          <torusGeometry args={[RING_RADIUS, 0.032, 10, 32]} />
          {material}
        </mesh>
      </Billboard>
    );
  }
  if (shape === "diamond") {
    return (
      <mesh scale={[0.95, 1.25, 0.95]}>
        <octahedronGeometry args={[0.12]} />
        {material}
      </mesh>
    );
  }
  return (
    <mesh>
      <sphereGeometry args={[0.11, 24, 24]} />
      {material}
    </mesh>
  );
}

// The chosen marker swells once (to 1.5 times and back, PULSE_MS) so the eye finds it. In the
// 3D scene, so not CSS: three.js draws it, and it is moved frame by frame here. Off with less
// motion asked for and in lite mode. Returns the ref for the chosen marker's mesh.
const PULSE_MS = 400;
function useSelectPulse(selected) {
  const mesh = useRef(null);
  const start = useRef(null);
  const scaled = useRef(null); // the marker last swollen: back to its size when another is chosen
  useEffect(() => {
    scaled.current?.scale.setScalar(1);
    start.current = selected == null || reducedMotion() || liteMode() ? null : performance.now();
  }, [selected]);
  useFrame(() => {
    if (start.current == null || !mesh.current) return;
    const t = Math.min(1, (performance.now() - start.current) / PULSE_MS);
    scaled.current = mesh.current;
    mesh.current.scale.setScalar(1 + 0.5 * Math.sin(Math.PI * t) * (1 - t));
    if (t === 1) start.current = null;
  });
  return mesh;
}
