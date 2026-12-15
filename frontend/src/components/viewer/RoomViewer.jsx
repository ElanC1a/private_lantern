import { OrbitControls } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";
import { useState } from "react";
import * as THREE from "three";
import ChangeMarkers from "./ChangeMarkers";
import EyeDome from "./EyeDome";
import Measure from "./Measure";
import Momentum from "./Momentum";
import { CameraMarkers, PhotoRig } from "./PhotoCameras";
import PointCloud from "./PointCloud";
import SurfaceLayer from "./SurfaceLayer";
import Walk, { OVERVIEW } from "./Walk";

// The 3D view.
//   mode "before"  → the room before
//   mode "after"   → the room after
//   mode "changes" → the after room faded, with coloured markers on what changed
//   mode "overlay" → both scans, tinted separately for inspecting alignment
//
// Controls (OrbitControls): left-drag rotates, right-drag pans; on a phone one finger rotates and
// two pan. Zooming (the wheel, a trackpad, a pinch, a middle-button drag) is Momentum.jsx's: the
// view glides towards the spot under the pointer and eases to a stop. With a surface, a tap walks
// to the spot (Walk.jsx).
// Eye-dome lighting outlines depth steps, so the sparse points read as surfaces.
// With `showCameras`, the places the frames were taken are drawn; clicking one calls
// `onPickPhoto(index)`, and while `photo` is set the view sits in that camera (the page draws the
// photo itself over the canvas, and gets `onPhotoArrive` once the view is there).
// `look` "surface" draws the scan's surface mesh (model.surfaces) instead of its points, in the
// before and after views; the points stay until the mesh is there, and if it cannot be loaded.
// `onLookStatus({ surface, status })` reports the download of that surface (SurfaceLayer's
// status), so the page can tell an answer about the surface shown now from an older one. Once
// the mesh is drawn, tapping a spot walks there (Walk.jsx); a new `viewRequest`
// ({ kind: "overview" }) goes back above the room; `onInside(bool)` says when the view goes down
// into the room or out of it (Walk.jsx).
// `tool` is how the person looks closer: "orbit" (turn the room from outside), "walk" (stand in it
// and move with the directions in `held`, see Walk.jsx) or "measure" (pick two points: `measure`
// holds them, `onMeasure` gets a new one, `measureLabel` is the length to show; Measure.jsx).
// `commands` (viewCommands.js createViewBus) carries the keyboard's and the page's buttons' turn,
// tilt, zoom and pan (Momentum.jsx) and Measure's pick under the crosshair (`onMeasureMiss`: none
// there). `panDrag`: one finger, or the left mouse button, pans instead of turning (the page's Pan
// switch, for a single pointer).
export const FOV = 50;
const DRAG_TURNS = { mouse: { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN }, touch: { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_PAN } };
const DRAG_PANS = { mouse: { ...DRAG_TURNS.mouse, LEFT: THREE.MOUSE.PAN }, touch: { ...DRAG_TURNS.touch, ONE: THREE.TOUCH.PAN } };

export default function RoomViewer({ model, mode, selected, onSelect, cameras = [], showCameras = false, photo = null, onPickPhoto, onPhotoArrive, look = "points", onLookStatus, viewRequest, onInside, tool = "orbit", held, measure = [], onMeasure, onMeasureMiss, measureLabel, commands, panDrag = false, children }) {
  const [tap, setTap] = useState(null);
  const cloud = mode === "before" ? model.before : model.after;
  const surface = look === "surface" && mode !== "changes" ? model.surfaces?.[mode] : null;
  const walkable = surface && !photo && tool !== "measure"; // measuring: a tap picks a point instead
  const request = [tap, viewRequest].filter(Boolean).sort((a, b) => a.at - b.at).at(-1) ?? null; // the newest
  // The points, with eye-dome lighting (it renders the whole scene, so it goes with whatever draws
  // the room as points; the mesh carries its own shading from the photos).
  const points = <>
    <PointCloud cloud={cloud} faded={mode === "changes"} />
    <EyeDome strength={mode === "changes" ? 0.5 : 1} />
  </>;

  return (
    <Canvas
      camera={{ position: OVERVIEW.position, fov: FOV, near: 0.02, far: 200 }}
      onPointerMissed={() => onSelect(null)} // click on empty space → deselect
    >
      <color attach="background" args={["#14151a"]} />
      {mode === "overlay" ? <>
        <PointCloud cloud={model.before} tint="#50abee" />
        <PointCloud cloud={model.after} tint="#f3ac62" />
        <EyeDome />
      </> : surface ? (
        // The points stay until the mesh is there, and if it cannot be loaded (SurfaceLayer's fallback).
        <SurfaceLayer
          surface={surface}
          fallback={points}
          onTap={walkable ? (t) => setTap({ kind: "tap", ...t, at: performance.now() }) : undefined}
          onStatus={(status) => onLookStatus?.({ surface, status })}
        />
      ) : points}
      {mode === "changes" && (
        <ChangeMarkers changes={model.changes} selected={selected} onSelect={onSelect} />
      )}
      {showCameras && cameras.length > 0 && !photo && (
        <CameraMarkers cameras={cameras} onPick={onPickPhoto} />
      )}
      <OrbitControls makeDefault target={OVERVIEW.target} maxPolarAngle={Math.PI / 2 - 0.05} enableZoom={false}
        mouseButtons={(panDrag ? DRAG_PANS : DRAG_TURNS).mouse} touches={(panDrag ? DRAG_PANS : DRAG_TURNS).touch} />
      <Momentum zoom={tool !== "walk"} request={request} commands={commands} />
      <Walk request={request} room={model.room} eye={eyeHeight(cameras)} held={held} walking={tool === "walk" && !photo} onInside={onInside} />
      {tool === "measure" && !photo && <Measure cloud={cloud} points={measure} onPoint={onMeasure} onMiss={onMeasureMiss} label={measureLabel} commands={commands} />}
      <PhotoRig photo={photo} fov={FOV} onArrive={onPhotoArrive} />
      {children}
    </Canvas>
  );
}

// The height the photos were taken at (the middle one), in the viewer's units; null without photos.
export function eyeHeight(cameras) {
  const values = cameras.map((c) => c.position[1]);
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}
