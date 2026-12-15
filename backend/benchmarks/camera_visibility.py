"""Replay camera evidence for geometric change markers from an alignment benchmark."""

import argparse
import json
from pathlib import Path

import numpy as np

from benchmarks.alignment import DEMOS, TRUTH, matrix, project, write_results
from twin.geometry import Camera, PERSIST_TOLERANCE_M, depth_buffer, sample_depth_buffers, visibility_evidence


def room_cameras(scan_dir, scan_to_world):
    entries = json.loads((scan_dir / "cameras.json").read_text())["cameras"]
    if not entries:
        raise ValueError(f"No registered cameras in {scan_dir}.")
    linear = scan_to_world[:3, :3]
    scale = np.linalg.norm(linear[:, 0])
    cameras = []
    for c in entries:
        camera = Camera(np.asarray(c["position"]), np.asarray(c["rotation"]), np.asarray(c["focal"]),
                        np.asarray(c["principal_point"]), (c["width"], c["height"]))
        cameras.append(camera.transformed(scale, linear / scale, scan_to_world[:3, 3]))
    return cameras


def layout_samples(points, cameras, boxes):
    """Ray-cast the scripted layout at each query pixel, using the renderer's own intersection."""
    from reconstruction.demo_rooms import _nearest

    for camera in cameras:
        pixels, depth = camera.project(points)
        inside = camera.inside(pixels, depth)
        surface = np.full(len(points), np.inf)
        if inside.any():
            # Direction has optical-axis component 1, so the ray parameter is camera depth in metres.
            rays = (points[inside] - camera.centre) / depth[inside, None]
            surface[inside] = _nearest(np.broadcast_to(camera.centre, rays.shape), rays, boxes)
        yield inside, depth, surface


def scan_inputs(name, room, manifest):
    if "capture" in room:
        if manifest is None:
            raise ValueError(f"{name} needs --manifest from the capture used for this report.")
        capture = room["capture"]
        ids = json.loads(manifest.read_text())[name]
        data = manifest.parent.parent
        saved = json.loads((data / "comparisons" / f"{ids['comparison']}.json").read_text())
        if any(saved[side] != ids[side] for side in ("before", "after")) or saved["after_to_before"] != capture["after_to_before"]:
            raise ValueError(f"The manifest and embedded {name} capture describe different scan pairs.")
        scans = {side: (data / "scans" / ids[side], capture[side]) for side in ("before", "after")}
    else:
        if name not in TRUTH:
            raise ValueError(f"No shipped demo or embedded scan pair for {name}.")
        root = DEMOS / name
        saved = json.loads((root / "comparison.json").read_text())
        scans = {side: (root / side, json.loads((root / side / "model.json").read_text())["points"])
                 for side in ("before", "after")}
    return scans, matrix(**saved["after_to_before"])


def scan_to_world(room, run, saved_after_to_before):
    # Recover the before placement from the saved pair. The measured run supplies the after
    # placement, so its camera rays line up with the same clusters shown in the debugger.
    before = room["runs"]["shipped"]["after_to_world"] @ np.linalg.inv(saved_after_to_before)
    return {"before": before, "after": np.asarray(run["after_to_world"])}


def inspect_room(name, room, run_key, manifest, layout=None, *, record=False):
    if layout and (room["events"] != TRUTH[layout]["events"] or (name in TRUTH and name != layout)):
        raise ValueError(f"The {layout} layout does not match the recorded fixture for {name}.")
    run = room["runs"].get(run_key)
    if not run or "evidence" not in run:
        reason = (run or {}).get("error", "choose a measured run that recorded its clusters")
        raise ValueError(f"{name}, run {run_key}: {reason}.")
    evidence = run["evidence"]
    if not run["predictions"]:
        return []
    inputs, saved = scan_inputs(name, room, manifest)
    transforms = scan_to_world(room, run, saved)
    rows = []
    for side, other in (("before", "after"), ("after", "before")):
        clusters = evidence[side]
        if not clusters:
            continue
        scan_dir, xyz = inputs[other]
        cameras = room_cameras(scan_dir, transforms[other])
        if layout is None:
            cloud = project(xyz, transforms[other])
            buffers = [depth_buffer(camera, cloud) for camera in cameras]
        else:
            from reconstruction.demo_rooms import ROOMS

            scene = ROOMS[layout]
            width, height, depth = scene.size
            boxes = [([-width / 2, 0, -depth / 2], [width / 2, height, depth / 2])]
            boxes.extend((box.lo, box.hi) for box in getattr(scene, other))
        for marker, (prediction, source) in enumerate(zip(run["predictions"], evidence["sources"], strict=True), 1):
            if source[side] is None:
                continue
            points = np.asarray(clusters[source[side]])
            samples = (sample_depth_buffers(points, buffers) if layout is None
                       else layout_samples(points, cameras, boxes))
            votes = visibility_evidence(len(points), samples, PERSIST_TOLERANCE_M, diagnostics=True)
            if record:
                depth_source = "layout" if layout else "sparse"
                visibility = source.setdefault("camera_visibility", {})
                visibility.setdefault(depth_source, {})[other] = votes
            rows.append((marker, prediction, other, votes))
    return sorted(rows, key=lambda row: row[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="results.json with recorded cluster points")
    parser.add_argument("--room", help="inspect one room (default: all rooms in the report)")
    parser.add_argument("--run", default="100", help="measured iteration cap (default: 100)")
    parser.add_argument("--manifest", type=Path, help="capture manifest.json for embedded local scans")
    parser.add_argument("--layout", choices=TRUTH, help="ray-cast this known synthetic layout instead of sparse depths")
    parser.add_argument("--output", type=Path, help="write the full report with the selected camera evidence for the debugger")
    args = parser.parse_args()
    if args.layout and not args.room:
        parser.error("--layout requires --room to identify the capture that used this layout")
    try:
        original_stat = args.results.stat()
        report = json.loads(args.results.read_text())
        rooms = report["rooms"]
        for name in ([args.room] if args.room else rooms):
            rows = inspect_room(name, rooms[name], args.run, args.manifest, args.layout, record=args.output is not None)
            print(f"\n{name} · {args.run} iterations · {args.layout + ' layout depth' if args.layout else 'sparse depth'}")
            print("marker kind     tested in   views  in frame   free   same  blocked  no depth  reached  benchmark match")
            for marker, prediction, side, votes in rows:
                shares = " ".join(f"{votes[key]:6.0%}" for key in ("in_view", "free", "occupied", "occluded", "no_depth", "reached"))
                label = prediction["matched_object"] or "false alarm"
                print(f"{marker:>6} {prediction['kind']:<8} {side:<10} {votes['views']:>4}  {shares}  {label}")
            if not rows:
                print("No predictions.")
        if args.output:
            if args.output.resolve() == args.results.resolve():
                current = args.results.stat()
                if current.st_ino != original_stat.st_ino or current.st_mtime_ns != original_stat.st_mtime_ns:
                    raise ValueError("The input report changed during replay. Reload it and try again.")
            write_results(args.output, report)
    except (OSError, KeyError, ValueError) as exc:
        parser.exit(1, f"Cannot inspect camera evidence: {exc}\n")


if __name__ == "__main__":
    main()
