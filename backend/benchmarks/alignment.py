"""Compare ICP limits on shipped demos and locally reconstructed fixtures."""

import argparse
import itertools
import json
import platform
import statistics
import sys
import tempfile
import time
from importlib import metadata
from pathlib import Path

import numpy as np

from demo_geometry import DEMO_FRAME_COUNT, SEMINAR_WALKS, demo_walk_poses, fit_camera_path

HERE = Path(__file__).resolve().parent
DEMOS = HERE.parents[1] / "frontend/public/demo"
DEFAULT_OUT = HERE.parent / "data/alignment-benchmark"
DEBUG_REPORTS = json.loads((HERE / "debug_reports.json").read_text())
TRUTH = json.loads((HERE / "demo_truth.json").read_text())


def matrix(scale, rotation, translation):
    result = np.eye(4)
    result[:3, :3] = scale * np.asarray(rotation)
    result[:3, 3] = translation
    return result


def project(points, transform):
    return np.asarray(points) @ transform[:3, :3].T + transform[:3, 3]


def score(events, predictions, margin):
    """Match by kind and distance to the rendered 3D boxes, including both ends of a move."""
    choices = []
    for event in events:
        candidates = [(None, 0.0)]
        for i, prediction in enumerate(predictions):
            if event["kind"] != prediction["kind"]:
                continue
            ends = ["position", "previous_position"] if event["kind"] == "moved" else ["position"]
            distances = []
            for end in ends:
                delta = np.abs(np.subtract(event[end], prediction[end])) - np.asarray(event["size"]) / 2
                distances.append(np.linalg.norm(np.maximum(delta, 0)))
            if max(distances) <= margin:
                candidates.append((i, sum(distances)))
        choices.append(candidates)

    # At most three truth events per demo. Maximise distinct matches, then minimise box distance.
    best, best_rank = {}, (0, 0.0)
    for assignment in itertools.product(*choices):
        matches = {i: events[j]["label"] for j, (i, _) in enumerate(assignment) if i is not None}
        if len(matches) != sum(i is not None for i, _ in assignment):
            continue
        rank = (len(matches), -sum(distance for _, distance in assignment))
        if rank > best_rank:
            best, best_rank = matches, rank
    for i, prediction in enumerate(predictions):
        prediction["matched_object"] = best.get(i)
    missed = [event["label"] for event in events if event["label"] not in best.values()]
    return {"hits": len(best), "false_alarms": len(predictions) - len(best), "missed": missed}


def evaluate(transform, changes, before_world, after_world, events, margin):
    after_via_before = before_world @ transform
    relative = after_via_before[:3, :3] @ np.linalg.inv(after_world[:3, :3])
    scale_ratio = np.cbrt(np.linalg.det(relative))
    cos = (np.trace(relative / scale_ratio) - 1) / 2
    predictions = []
    for change in changes:
        prediction = {"kind": change["kind"], "position": project(change["position"], before_world).tolist(),
                      "label": change.get("label"), "uncertain": change.get("uncertain", False)}
        if change.get("previous_position") is not None:
            prediction["previous_position"] = project(change["previous_position"], before_world).tolist()
        predictions.append(prediction)
    return {
        **score(events, predictions, margin),
        "translation_cm": 100 * np.linalg.norm(after_via_before[:3, 3] - after_world[:3, 3]),
        "rotation_deg": np.degrees(np.arccos(np.clip(cos, -1, 1))),
        "scale_error_pct": 100 * (scale_ratio - 1),
        "predictions": predictions,
        "after_to_world": after_via_before.tolist(),
    }


def timed_run(models, cap, repeats, before_world, after_world, events, margin):
    from changes import describe
    from changes.alignment import AlignmentError, align
    from changes.candidates import find_clusters
    from changes.matching import MatchTrace, match_moves

    alignment_times, total_times = [], []
    for _ in range(repeats):
        start = time.perf_counter()
        try:
            transform = align(*models, max_iterations=cap)
        except AlignmentError as error:
            return {"error": str(error), "elapsed_s": time.perf_counter() - start}
        alignment_times.append(time.perf_counter() - start)
        found = find_clusters(*models, transform)
        missing, new = found.missing, found.new
        trace = MatchTrace()
        changes = describe(match_moves(missing, new, trace=trace, faded=found.faded, metre=found.metre, cell=found.cell),
                           trace, found)
        total_times.append(time.perf_counter() - start)
    result = evaluate(matrix(transform.scale, transform.rotation, transform.translation),
                      [c.model_dump() for c in changes], before_world, after_world, events, margin)
    # Replay only matching on the very same clusters, outside the production timing.
    trace = MatchTrace()
    if describe(match_moves(missing, new, trace=trace, faded=found.faded, metre=found.metre, cell=found.cell), trace, found) != changes:
        raise RuntimeError("Traced matches differ from the timed detector output.")
    result["evidence"] = {
        "before": [project(points, before_world).round(5).tolist() for points in missing],
        "after": [project(points, before_world).round(5).tolist() for points in new],
        "sources": [{"before": i, "after": j} for i, j in trace.sources],
        "tested": [{"before": i, "after": j, "decision": decision} for (i, j), decision in trace.tested.items()],
    }
    result.update(align_s=statistics.median(alignment_times), total_s=statistics.median(total_times),
                  alignment_samples_s=alignment_times, total_samples_s=total_times)
    return result


def write_results(path, report):
    """Publish a complete report in one rename so the debugger can read it during a run."""
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8")
    temp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(json.dumps(report, allow_nan=False))
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def write_report(out, report, clouds):
    out.mkdir(parents=True, exist_ok=True)
    write_results(out / "results.json", report)
    template = (HERE / "alignment_report.html").read_text()
    # The 2D report links to the 3D inspector, which loads the full evidence from results.json.
    rooms = {}
    for name, room in report["rooms"].items():
        runs = {cap: {k: v for k, v in run.items() if k != "evidence"} for cap, run in room["runs"].items()}
        rooms[name] = {"events": room["events"], "runs": runs, "local_capture": "capture" in room}
    directory = out.resolve()
    source = directory.name if directory.parent == DEFAULT_OUT.parent and directory.name in DEBUG_REPORTS else "file"
    payload = json.dumps({"report": {**report, "rooms": rooms}, "clouds": clouds, "source": source},
                         separators=(",", ":"), allow_nan=False)
    tmp = out / "report.html.tmp"
    tmp.write_text(template.replace("/*BENCHMARK_DATA*/", payload.replace("<", "\\u003c")))
    tmp.replace(out / "report.html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", nargs="*", type=int, default=[35, 60, 100, 150],
                        help="iteration caps; omit the values to inspect just the saved comparisons")
    parser.add_argument("--rooms", nargs="+", choices=[*TRUTH, *SEMINAR_WALKS])
    parser.add_argument("--capture", type=Path, help="demo_rooms output directory with a finished furniture scan pair")
    parser.add_argument("--camera-visibility", action="store_true",
                        help="include reconstructed camera depth evidence for each measured prediction (requires OpenCV)")
    parser.add_argument("--repeats", type=int, default=1, help="report median wall times across this many runs")
    parser.add_argument("--margin", type=float, default=0.2, help="maximum distance to a truth box, in metres")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if args.repeats < 1 or any(i < 1 for i in args.iterations) or not np.isfinite(args.margin) or args.margin < 0:
        parser.error("iterations and repeats must be positive and margin must be finite and non-negative")
    caps = list(dict.fromkeys(args.iterations))
    records = {}
    if args.capture:
        manifest = args.capture / "manifest.json"
        if not manifest.is_file():
            parser.error(f"No capture manifest at {manifest}")
        records = json.loads(manifest.read_text())
    captured = [key for key in SEMINAR_WALKS if key in records]
    if args.capture and not args.rooms and not captured:
        parser.error(f"No seminar walk in {manifest}")
    rooms = args.rooms or [*TRUTH, *captured]
    for key in rooms:
        if key in SEMINAR_WALKS and not all(records.get(key, {}).get(field) for field in ("before", "after", "comparison")):
            parser.error(f"{key} requires --capture with its finished demo_rooms comparison")
    report = {"iterations": caps, "repeats": args.repeats, "margin_m": args.margin, "rooms": {},
              "environment": {"python": sys.version.split()[0], "machine": platform.machine(), "numpy": np.__version__}}
    if caps:
        from models import RoomModel
        report["environment"]["scipy"] = metadata.version("scipy")
    clouds = {}
    for key in dict.fromkeys(rooms):
        local = key in SEMINAR_WALKS
        scene = TRUTH["seminar-room"] if local else TRUTH[key]
        if local:
            data_dir = args.capture.parent
            capture = records[key]
            centres, _ = SEMINAR_WALKS[key](DEMO_FRAME_COUNT)
            saved = json.loads((data_dir / "comparisons" / f"{capture['comparison']}.json").read_text())
        else:
            centres, _ = demo_walk_poses(key)
            saved = json.loads((DEMOS / key / "comparison.json").read_text())
        worlds, models, samples = [], [], {}
        capture_points = {}
        for side in ("before", "after"):
            scan_dir = data_dir / "scans" / capture[side] if local else DEMOS / key / side
            worlds.append(matrix(*fit_camera_path(scan_dir, centres)))
            model_file = "room_model.json" if local else "model.json"
            points = json.loads((scan_dir / model_file).read_text())["points"]
            if local:
                capture_points[side] = points
            if caps:
                models.append(RoomModel(points=points))
            rng = np.random.default_rng(0)
            sample = np.asarray(points)[rng.choice(len(points), min(3000, len(points)), replace=False)]
            samples[side] = (project(sample, worlds[0]) if side == "before" else sample).round(4).tolist()
        clouds[key] = samples
        transform = matrix(**saved["after_to_before"])
        runs = {"shipped": evaluate(transform, saved["changes"], *worlds, scene["events"], args.margin)}
        room = report["rooms"][key] = {"events": scene["events"], "runs": runs}
        if local:
            room["capture"] = {**capture_points, "after_to_before": saved["after_to_before"]}
        for cap in caps:
            run = timed_run(models, cap, args.repeats, *worlds, scene["events"], args.margin)
            runs[str(cap)] = run
            if args.camera_visibility and "evidence" in run:
                from benchmarks.camera_visibility import inspect_room

                inspect_room(key, room, str(cap), manifest if local else None, record=True)
            if "error" in run:
                print(f"{key:14} {cap:4}  alignment failed: {run['error']}", flush=True)
            else:
                print(f"{key:14} {cap:4}  {run['translation_cm']:6.2f} cm  {run['hits']} hits  "
                      f"{run['false_alarms']:3} false  {len(run['missed'])} missed  "
                      f"{run['align_s']:.2f}s align  {run['total_s']:.2f}s total", flush=True)
            write_report(args.out, report, clouds)
    write_report(args.out, report, clouds)
    print(f"Open {args.out / 'report.html'}\nResults {args.out / 'results.json'}")


if __name__ == "__main__":
    main()
