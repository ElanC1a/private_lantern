"""Compare camera and local surface verification on the same recorded predictions."""

import argparse
import json
from pathlib import Path

import numpy as np

from benchmarks.alignment import TRUTH, matrix, project, score, timed_run, write_results
from benchmarks.camera_visibility import room_cameras, scan_inputs, scan_to_world
from benchmarks.verification import camera_verdict, floor_verdict
from demo_geometry import DEMO_FRAME_COUNT, SEMINAR_WALKS, demo_walk_poses, fit_camera_path
from twin.geometry import depth_buffer


SIDES = ("before", "after")
KINDS = ("new", "missing", "moved")


def reverse_event(event):
    if event["kind"] == "moved":
        return {**event, "position": event["previous_position"], "previous_position": event["position"]}
    return {**event, "kind": "missing" if event["kind"] == "new" else "new"}


def reverse_replay(run):
    """Swap labels and cluster sides in the same world frame for a saved replay."""
    evidence = run["evidence"]
    return {**run, "predictions": [reverse_event(prediction) for prediction in run["predictions"]],
            "evidence": {"before": evidence["after"], "after": evidence["before"],
                         "sources": [{"before": source["after"], "after": source["before"]}
                                     for source in evidence["sources"]]}}


def measures(events, predictions, statuses, margin):
    confirmed = [item.copy() for item, status in zip(predictions, statuses, strict=True) if status == "confirmed"]
    verdict = score(events, confirmed, margin)
    by_kind = {kind: {"hits": sum(p["kind"] == kind and p["matched_object"] is not None for p in confirmed),
                     "misses": sum(e["kind"] == kind and e["label"] in verdict["missed"] for e in events),
                     "false_alarms": sum(p["kind"] == kind and p["matched_object"] is None for p in confirmed)}
               for kind in KINDS}
    split = []
    for event in events:
        if event["kind"] != "moved" or event["label"] not in verdict["missed"]:
            continue
        endpoints = [{**event, "label": event["label"] + " old", "kind": "missing",
                      "position": event["previous_position"]},
                     {**event, "label": event["label"] + " new", "kind": "new"}]
        if score(endpoints, [item.copy() for item in confirmed], margin)["hits"] == 2:
            split.append(event["label"])
    return {**verdict, "uncertain": statuses.count("uncertain"),
            "same_local_surface": statuses.count("same local surface"), "by_kind": by_kind, "split_moves": split}


def verify_run(run, events, inputs, transforms, margin):
    evidence = run["evidence"]
    predictions = run["predictions"]
    clouds = {side: project(inputs[side][1], transforms[side]) for side in SIDES}
    buffers = {}
    for side in SIDES:
        if any(prediction["kind"] == ("new" if side == "before" else "missing") for prediction in predictions):
            cameras = room_cameras(inputs[side][0], transforms[side])
            buffers[side] = [depth_buffer(camera, clouds[side], splat=0) for camera in cameras]
    points = np.concatenate(list(clouds.values()))
    cell = 0.03 * np.quantile(np.linalg.norm(points - np.median(points, axis=0), axis=1), 0.9)
    statuses = {key: [] for key in ("baseline", "camera", "floor", "combined")}
    markers = []
    for prediction, source in zip(predictions, evidence["sources"], strict=True):
        statuses["baseline"].append("confirmed")
        kind = prediction["kind"]
        if kind == "moved":
            for key in ("camera", "floor", "combined"):
                statuses[key].append("confirmed")
            markers.append(None)
            continue
        side, other = ("after", "before") if kind == "new" else ("before", "after")
        cluster = np.asarray(evidence[side][source[side]])
        camera = camera_verdict(cluster, buffers[other], cell)
        floor = floor_verdict(cluster, tuple(clouds.values()), cell)
        floor_supported = floor["status"] == "same local surface"
        if floor_supported and camera["status"] == "confirmed":
            combined = {"status": "uncertain", "reason": "Free-space evidence conflicts with the local surface"}
        elif floor_supported:
            combined = {"status": "same local surface", "reason": "Both scans support the local surface"}
        else:
            combined = {key: camera[key] for key in ("status", "reason")}
        statuses["camera"].append(camera["status"])
        statuses["floor"].append("same local surface" if floor_supported else "confirmed")
        statuses["combined"].append(combined["status"])
        markers.append({"camera": camera, "floor": floor, "combined": combined})
    return markers, {name: measures(events, predictions, variant, margin) for name, variant in statuses.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--room", required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--run", type=int, default=100)
    parser.add_argument("--fresh", action="store_true", help="rerun alignment and candidate detection")
    parser.add_argument("--reverse", action="store_true", help="swap the two scans for a removal check")
    parser.add_argument("--output", type=Path, help="write a new annotated results file for Other results")
    args = parser.parse_args()
    if args.output and (args.reverse or args.output.resolve() == args.results.resolve()):
        parser.error("--output needs a separate destination and a forward run")
    try:
        report = json.loads(args.results.read_text())
        room = report["rooms"][args.room]
        inputs, saved = scan_inputs(args.room, room, args.manifest)
        run_key = str(args.run)
        events = room["events"]
        if not args.fresh:
            run = room["runs"][run_key]
            transforms = scan_to_world(room, run, saved)
            if "evidence" not in run:
                raise ValueError(f"{args.room}, run {run_key} has no recorded clusters")
        if args.reverse:
            inputs = {side: inputs[other] for side, other in zip(SIDES, reversed(SIDES), strict=True)}
            events = [reverse_event(event) for event in events]
            if not args.fresh:
                transforms = {"before": transforms["after"], "after": transforms["before"]}
                run = reverse_replay(run)
        if args.fresh:
            from models import RoomModel

            # Fit each camera walk for the metric reporting frame. The detector
            # independently estimates alignment from the two point clouds.
            if args.room in SEMINAR_WALKS:
                centres, _ = SEMINAR_WALKS[args.room](DEMO_FRAME_COUNT)
            else:
                scene = TRUTH[args.room]
                centres, _ = demo_walk_poses(args.room)
            worlds = [matrix(*fit_camera_path(Path(inputs[side][0]), centres)) for side in SIDES]
            models = [RoomModel(points=inputs[side][1]) for side in SIDES]
            run = timed_run(models, args.run, 1, *worlds, events, report["margin_m"])
            if "error" in run:
                raise ValueError(run["error"])
            transforms = {"before": worlds[0], "after": np.asarray(run["after_to_world"])}
            room["runs"][run_key] = run
        markers, summary = verify_run(run, events, inputs, transforms, report["margin_m"])
        for i, (prediction, verdict) in enumerate(zip(run["predictions"], markers, strict=True), 1):
            if verdict is None:
                continue
            label = prediction["matched_object"] or "unmatched"
            camera = verdict["camera"]
            floor = verdict["floor"]
            print(f"#{i} {prediction['kind']} {label}  "
                  f"camera {camera['status']} ({camera['largest_patch']}/{camera['point_count']} connected, "
                  f"needs {camera['required_points']})  floor {floor['supported_points']}/{floor['point_count']}")
        print(json.dumps(summary))
        if args.output:
            for source, verdict in zip(run["evidence"]["sources"], markers, strict=True):
                if verdict is not None:
                    source["verification"] = verdict
            run["verification_summary"] = summary
            args.output.parent.mkdir(parents=True, exist_ok=True)
            write_results(args.output, report)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"Cannot verify changes: {error}\n")


if __name__ == "__main__":
    main()
