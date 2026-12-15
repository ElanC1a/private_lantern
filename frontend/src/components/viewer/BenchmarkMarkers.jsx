import { Edges, Line } from "@react-three/drei";
import { useThree } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import { Box3, Vector3 } from "three";

function ClusterPoints({ points, color }) {
  const positions = useMemo(() => new Float32Array(points.flat()), [points]);
  return <points renderOrder={16}>
    <bufferGeometry><bufferAttribute attach="attributes-position" args={[positions, 3]} /></bufferGeometry>
    <pointsMaterial color={color} size={0.045} transparent depthTest={false} depthWrite={false} toneMapped={false} />
  </points>;
}

export default function BenchmarkMarkers({ run, events, score, withheld, showWithheld, transform, showTruth, showPredictions, selectedOnly,
  selected, truth, evidence, partner, showPoints, onSelect }) {
  const controls = useThree(state => state.controls);
  const camera = useThree(state => state.camera);
  const active = run.predictions[selected];
  const activeMatch = score.byIndex.get(selected);
  useEffect(() => {
    const focus = truth ?? active;
    if (!focus || !controls) return;
    const bounds = new Box3();
    const include = p => bounds.expandByPoint(new Vector3(...p).applyMatrix4(transform));
    include(focus.position);
    if (focus.previous_position) include(focus.previous_position);
    if (partner) partner.points.forEach(include);
    const target = bounds.getCenter(new Vector3());
    const span = bounds.getSize(new Vector3()).length();
    const distance = Math.max(2.5, 0.65 * span / (Math.tan(camera.fov * Math.PI / 360) * Math.min(1, camera.aspect)));
    const offset = camera.position.clone().sub(controls.target).setLength(distance);
    camera.position.copy(target).add(offset);
    controls.target.copy(target);
    controls.update();
  }, [active, truth, partner, camera, controls, transform]);

  return (
    <group matrix={transform} matrixAutoUpdate={false}>
      {showTruth && events.map(event => {
        const match = score.byLabel.get(event.label);
        const color = match && !match.partial ? "#ffffff" : "#ffd451";
        const foundOldLocation = match?.partial && run.predictions[match.indices[0]].kind === "missing";
        return <group key={event.label}>
          {[event.previous_position, event.position].filter(Boolean).map((p, i) => (
            <mesh key={i} position={p}>
              <boxGeometry args={event.size} />
              <meshBasicMaterial visible={false} />
              <Edges color={match?.partial && (i === 0) === foundOldLocation ? "#ffffff" : color}
                lineWidth={event === truth || event.label === activeMatch?.label ? 3 : 1}
                renderOrder={10} transparent depthTest={false} depthWrite={false} />
            </mesh>
          ))}
          {event.previous_position && <Line points={[event.previous_position, event.position]} color={color} dashed dashSize={0.08} gapSize={0.06} renderOrder={10} transparent depthTest={false} depthWrite={false} />}
        </group>;
      })}
      {showPredictions && run.predictions.map((p, i) => {
        if ((selectedOnly && selected !== i) || (withheld?.[i] && !showWithheld)) return null;
        const color = withheld?.[i] ? "#a8adb8" : score.byIndex.has(i) ? "#79f3c8" : "#ff8da4";
        return <group key={i}>
          {p.previous_position && <Line points={[p.previous_position, p.position]} color={color} transparent depthTest={false} depthWrite={false} renderOrder={12} />}
          <mesh position={p.position} renderOrder={13} onClick={event => {
            event.stopPropagation();
            onSelect(i === selected ? null : i);
          }}>
            <sphereGeometry args={[i === selected ? 0.105 : 0.065, 12, 8]} />
            <meshBasicMaterial color={color} transparent depthTest={false} depthWrite={false} />
          </mesh>
        </group>;
      })}
      {showPoints && evidence?.clusters.map(c => (
        <ClusterPoints key={c.side} points={c.points} color={c.side === "before" ? "#00d9ff" : "#ff972e"} />
      ))}
      {showPoints && partner && partner.decision !== "paired" &&
        <ClusterPoints points={partner.points} color="#d38dff" />}
    </group>
  );
}
