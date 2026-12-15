"""Endpoint-verification variants on real scan pairs (opt-in experiment, see endpoint_verification.py).

Reads the truth files of benchmarks.real_pairs and the scan directories it reads, runs the
`changes` detector as api/worker.py does (a pair of AR scans is aligned and compared in metres;
`--classic` runs it as real_pairs.run_changes does, without `metric`), then verifies and scores
every change endpoint with the variants of benchmarks.endpoint_verification.

    python -m benchmarks.endpoint_real --truth data/real-truth-A --scans-dir data/scans \
        --variants baseline today endpoints relaxed endpoints-relaxed --reverse \
        --out data/overnight-A/real

Truth: a pair filmed with nothing changed scores every shown endpoint as a false alarm. A noted
change with places (see `pair_events`; besides the fields of real_pairs a change may give
`after_position`, its new place in the after scan's own coordinates) is matched by side and place
within `--margin`. A pair whose changes have no places, or whose truth lists no change although
something changed, is listed as `unlabelled`: only counts are given.

Units: AR scans are in metres. For classic scans give `to_metres` in the truth file (metres per
unit of the first scan); `--margin` is in metres and is converted to the units of each run's
before scan, and `size` (first-scan units) is scaled for a reversed run. Without a scale the
margin is taken in model units.

`--debugger DIR` also writes, per forward pair with places, `DIR/<room>/results.json` in the
format of benchmarks.alignment reports, readable as "Other results" in the 3D debugger: world
coordinates are the before scan's, in metres; both point clouds are embedded.

Depth for the camera rule (`--depth`): `points`, the opposite scan's points splatted into each
photo as in the synthetic benchmark, or `phone`, the phone's own depth image of each photo
(xr/frame_*.depth.png, AR scans) where there is one, else the points.

Nothing here changes the production detector or the defaults of benchmarks.verification.
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from benchmarks.endpoint_verification import evaluate_variant, variant_from_spec

INFO_FILE = "model_info.json"
DEFAULT_SIZE = (0.5, 0.5, 0.5)
"""Box of a noted change that gives a position but no size, in metres."""


def _matrix(transform):
    result = np.eye(4)
    result[:3, :3] = transform.scale * np.asarray(transform.rotation)
    result[:3, 3] = transform.translation
    return result


def phone_depth(root, name):
    """The phone's depth image of a photo in metres (0 = unknown), or None."""
    import cv2

    path = Path(root) / "xr" / f"{Path(name).stem}.depth.png"
    if not path.is_file():
        return None
    # np.fromfile: cv2.imread cannot open paths with non-ASCII characters on Windows.
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
    return None if image is None else image.astype(np.float32) / 1000.0


def detect(before_root, after_root, classic=False, forced=None):
    """The detector's reports with their clusters, in before-scan coordinates.

    Returns (run, context parts): `run` has `predictions` and `evidence` like a run of
    benchmarks.alignment.timed_run, with the points of faded places included. `forced`: a 4x4
    after-to-before matrix to use instead of the detector's alignment (for a pair it refuses).
    """
    from changes import compare, describe
    from changes.alignment import Alignment, align
    from changes.candidates import find_clusters
    from changes.matching import MatchTrace, match_moves
    from models import RoomModel

    before = RoomModel.model_validate_json((before_root / "room_model.json").read_text())
    after = RoomModel.model_validate_json((after_root / "room_model.json").read_text())
    metric = not classic and (before_root / INFO_FILE).is_file() and (after_root / INFO_FILE).is_file()
    if forced is None:
        transform = align(before, after, metric=metric)
    else:
        scale = float(np.cbrt(np.linalg.det(forced[:3, :3])))
        transform = Alignment(scale, forced[:3, :3] / scale, forced[:3, 3])
    found = find_clusters(before, after, transform, metric=metric)
    trace = MatchTrace()
    changes = describe(match_moves(found.missing, found.new, trace=trace, faded=found.faded, metre=found.metre,
                                   cell=found.cell), trace, found)
    if changes != compare(before, after, after_to_before=transform, metric=metric):
        raise RuntimeError("Traced changes differ from changes.compare.")
    predictions = []
    for change in changes:
        c = change.model_dump()
        prediction = {"kind": c["kind"], "position": list(c["position"]), "label": c.get("label"),
                      "uncertain": c.get("uncertain", False)}
        if c.get("previous_position") is not None:
            prediction["previous_position"] = list(c["previous_position"])
        predictions.append(prediction)
    evidence = {"before": [points.round(5).tolist() for points in found.missing],
                "after": [points.round(5).tolist() for points in found.new],
                "faded": [points.round(5).tolist() for points in found.faded],
                "sources": [{"before": i, "after": j, "faded": trace.faded.get(index)}
                            for index, (i, j) in enumerate(trace.sources)]}
    run = {"predictions": predictions, "evidence": evidence, "metric": metric, "cell": float(found.cell),
           "after_to_before": _matrix(transform).tolist()}
    clouds = (np.unique(np.asarray(before.points, float), axis=0),
              transform.apply(np.unique(np.asarray(after.points, float), axis=0)))
    return run, clouds, transform


def make_context(roots, clouds, transform, cell, depth="points"):
    """Verification context in before-scan coordinates: both clouds and each scan's depth buffers."""
    from benchmarks.camera_visibility import room_cameras
    from twin.geometry import depth_buffer, phone_depth_buffer

    worlds = {"before": np.eye(4), "after": _matrix(transform)}
    cloud = dict(zip(("before", "after"), clouds, strict=True))
    cache, used = {}, {"before": 0, "after": 0}

    def buffers(side, splat=0):
        if (side, splat) not in cache:
            names = [c["name"] for c in json.loads((roots[side] / "cameras.json").read_text())["cameras"]]
            scale = float(np.cbrt(np.linalg.det(worlds[side][:3, :3])))
            result, phone = [], 0
            for name, camera in zip(names, room_cameras(roots[side], worlds[side]), strict=True):
                image = phone_depth(roots[side], name) if depth == "phone" else None
                if image is None:
                    result.append(depth_buffer(camera, cloud[side], splat=splat))
                else:
                    result.append(phone_depth_buffer(camera, image * scale))
                    phone += 1
            cache[(side, splat)], used[side] = result, phone
        return cache[(side, splat)]

    return {"clouds": clouds, "cell": cell, "buffers": buffers, "phone_depth_frames": used}


def load_truth(path):
    """benchmarks.real_pairs truth rooms, each change with its optional `after_position` kept."""
    from benchmarks.real_pairs import TruthError, load_room

    files = sorted(f for f in path.glob("*.json") if not f.name.startswith("example")) if path.is_dir() else [path]
    if not files:
        raise TruthError(f"No truth files (*.json) in {path}")
    rooms = []
    for file in files:
        raw = json.loads(file.read_text(encoding="utf8"))
        room = load_room(raw, file.name)
        for change, source in zip(room["changes"], raw.get("changes") or [], strict=True):
            change["after_position"] = source.get("after_position")
        rooms.append(room)
    return rooms


def pair_events(changes, after_to_before, reverse=False):
    """Truth changes as endpoint events in the run's before-scan coordinates; None if one has no place.

    The old place of a change (`previous_position` of a move, `position` of a missing object) is in
    the first scan's coordinates. Its new place is `after_position`, in the second scan's own
    coordinates, if the truth gives one, else `position` in the first scan's coordinates (as
    real_pairs defines it). Places given in the run's after scan are brought over with the run's own
    alignment `after_to_before`, so a run is scored in the frame its reports are in. With
    `reverse` the scans are swapped: old and new places, and `missing` and `new`, change roles,
    and `size` (first-scan units) is scaled into the second scan's units.
    """
    matrix = np.asarray(after_to_before)
    grow = float(np.cbrt(np.linalg.det(matrix[:3, :3]))) if reverse else 1.0
    over = lambda p: (matrix[:3, :3] @ np.asarray(p, float) + matrix[:3, 3]).tolist()  # noqa: E731
    events = []
    for index, change in enumerate(changes):
        kind = change["kind"]
        if kind == "rotated":
            continue  # the detector has no rotation output (real_pairs: not scorable)
        old = change["previous_position"] if kind == "moved" else change["position"] if kind == "missing" else None
        new = None
        if kind in ("moved", "new"):
            if change.get("after_position") is not None:  # in the second scan's own coordinates
                new = list(change["after_position"]) if reverse else over(change["after_position"])
            elif change["position"] is not None:  # in the first scan's coordinates
                new = over(change["position"]) if reverse else list(change["position"])
        if old is not None:
            old = over(old) if reverse else list(old)
        if (kind in ("moved", "missing") and old is None) or (kind in ("moved", "new") and new is None):
            return None
        event = {"label": f"{change['label'] or 'object'} #{index + 1}",
                 "size": [grow * side for side in (change["size"] or DEFAULT_SIZE)]}
        if kind == "moved":
            event.update(kind="moved", previous_position=new if reverse else old, position=old if reverse else new)
        elif reverse:
            event.update(kind="new" if kind == "missing" else "missing", position=old if kind == "missing" else new)
        else:
            event.update(kind=kind, position=old if kind == "missing" else new)
        events.append(event)
    return events


def unit_metres(roots, run, to_metres, reverse):
    """Metres per unit of the run's before scan, or None if unknown."""
    if to_metres is None:
        return 1.0 if run["metric"] or all((root / INFO_FILE).is_file() for root in roots.values()) else None
    matrix = np.asarray(run["after_to_before"])
    return to_metres / float(np.cbrt(np.linalg.det(matrix[:3, :3]))) if reverse else float(to_metres)


def debugger_report(path, pair, run, events, result, variant, models, metres, margin):
    """Write the run as a benchmarks.alignment report with verification, for the 3D debugger.

    World coordinates are the before scan's times `metres`. The alignment errors of such a report
    compare with a known camera walk; a real pair has none, so they are written as 0.
    """
    from benchmarks.alignment import score
    from benchmarks.endpoint_verification import write_debug_report

    def world(values):
        return (np.asarray(values, float) * metres).round(4).tolist()

    def placed(item):
        moved = {key: world(item[key]) for key in ("position", "previous_position", "size") if item.get(key) is not None}
        return {**item, **moved}

    matrix = np.asarray(run["after_to_before"])
    scale = float(np.cbrt(np.linalg.det(matrix[:3, :3])))
    after_to_world = (np.diag([metres, metres, metres, 1.0]) @ matrix).tolist()
    world_events = [placed(event) for event in events]
    predictions = [placed(prediction) for prediction in run["predictions"]]
    scored = score(world_events, predictions, margin)
    evidence = run["evidence"]
    errors = {"translation_cm": 0.0, "rotation_deg": 0.0, "scale_error_pct": 0.0}
    debug_run = {**scored, **errors, "predictions": predictions, "after_to_world": after_to_world,
                 "evidence": {**{key: [world(points) for points in evidence[key]] for key in ("before", "after", "faded")},
                              "sources": evidence["sources"], "tested": []}}
    room = {"events": world_events,
            "runs": {"shipped": {**scored, **errors, "after_to_world": after_to_world}, "100": debug_run},
            "capture": {"before": models[0], "after": models[1],
                        "after_to_before": {"scale": scale, "rotation": (matrix[:3, :3] / scale).tolist(),
                                            "translation": matrix[:3, 3].tolist()}}}
    report = {"iterations": [100], "repeats": 1, "margin_m": margin, "rooms": {pair["room"]: room},
              "environment": {"source": "benchmarks.endpoint_real", "before": pair["before"], "after": pair["after"],
                              "metres_per_unit": metres}}
    write_debug_report(path, report, room, debug_run, result, variant, "100")


def run_pair(pair, scans_dir, variants, margin, depth="points", classic=False, reverse=False, forced=None,
             to_metres=None, debugger=None):
    from changes.alignment import AlignmentError

    ids = (pair["after"], pair["before"]) if reverse else (pair["before"], pair["after"])
    roots = {"before": scans_dir / ids[0], "after": scans_dir / ids[1]}
    entry = {"pair": pair["id"] + (" (reversed)" if reverse else ""), "room": pair["room"], "before": ids[0],
             "after": ids[1], "reverse": reverse, "depth": depth, "classic": classic, "variants": {}}
    start = time.perf_counter()
    try:
        run, clouds, transform = detect(roots["before"], roots["after"], classic, forced)
    except AlignmentError as error:
        entry["error"] = f"alignment_failed: {error}"
        return entry
    entry["detect_s"] = round(time.perf_counter() - start, 2)
    events = [] if pair["unchanged"] else pair_events(pair["changes"], run["after_to_before"], reverse) if pair["changes"] else None
    entry["forced_alignment"] = forced is not None
    entry["truth"] = "unchanged" if pair["unchanged"] else "unlabelled" if events is None else "positions"
    entry.update(metric=run["metric"], cell_m=run["cell"], after_to_before=run["after_to_before"],
                 reports={kind: sum(p["kind"] == kind for p in run["predictions"]) for kind in ("moved", "missing", "new")},
                 uncertain_reports=sum(bool(p["uncertain"]) for p in run["predictions"]))
    metres = unit_metres(roots, run, to_metres, reverse)
    entry.update(metres_per_unit=metres, margin_units=margin / (metres or 1.0))
    context = make_context(roots, clouds, transform, run["cell"], depth)
    written = False
    for variant in variants:
        result = evaluate_variant(run, events or [], context, variant, entry["margin_units"])
        if debugger is not None and events and not reverse and variant.verifier != "none" and not written:
            models = [json.loads((roots[side] / "room_model.json").read_text())["points"] for side in ("before", "after")]
            entry["debugger_report"] = str(debugger / pair["room"] / "results.json")
            debugger_report(debugger / pair["room"] / "results.json", pair, run, events, result, variant, models,
                            metres or 1.0, margin)
            written = True
        shown = [end for end in result["ends"] if end["kept"]]
        entry["variants"][variant.name] = {
            "detection": result["detection"], "association": result["association"], "strict": result["strict"],
            "shown_ends": {kind: sum(end["kind"] == kind for end in shown) for kind in ("missing", "new")},
            "ends": [{k: end[k] for k in ("report", "kind", "position", "linked", "kept")}
                     | {"points": len(run["evidence"][end["store"]][end["cluster"]]) if end["store"] else 0,
                        "verification": end["verification"]} for end in result["ends"]]}
    entry["phone_depth_frames"] = context["phone_depth_frames"]
    entry["predictions"] = run["predictions"]
    return entry


def line(entry, name):
    v = entry["variants"][name]
    d, a = v["detection"], v["association"]
    text = (f"{(entry['pair'] + (' [forced alignment]' if entry.get('forced_alignment') else ''))[:58]:58} {name:18} ends shown {d['hits'] + d['false_alarms']:3} "
            f"withheld {d['withheld']:3} | links shown {a['links_shown']:2}")
    if entry["truth"] == "unchanged":
        return text + f" | false alarms {d['false_alarms']}"
    if entry["truth"] == "positions":
        return text + (f" | {d['hits']} hit {d['misses']} miss {d['false_alarms']} FA ({d['withheld_true']} true withheld)"
                       f" | links {a['correct']} ok {a['wrong']} wrong {a['unresolved_both_ends']} unresolved")
    return text + " | unlabelled"


def main(argv=None):
    from benchmarks.real_pairs import room_pairs

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--truth", type=Path, required=True, help="benchmarks.real_pairs truth directory or file")
    parser.add_argument("--scans-dir", type=Path, required=True)
    parser.add_argument("--variants", nargs="+", default=["baseline", "today", "endpoints", "relaxed", "endpoints-relaxed"])
    parser.add_argument("--depth", choices=("points", "phone"), default="points")
    parser.add_argument("--classic", action="store_true", help="align and compare without `metric`, as real_pairs does")
    parser.add_argument("--reverse", action="store_true",
                        help="also run every pair with the scans swapped; a direction the detector refuses to align "
                             "is then run with the inverse of the other direction's alignment (marked forced)")
    parser.add_argument("--margin", type=float, default=0.3, help="metres (model units if the scale is unknown)")
    parser.add_argument("--debugger", type=Path,
                        help="directory for debugger-readable reports of the first verified variant (forward pairs with places)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    variants = [variant_from_spec(spec) for spec in args.variants]
    entries = []
    for room in load_truth(args.truth):
        for pair in room_pairs(room):
            options = {"depth": args.depth, "classic": args.classic, "to_metres": room["to_metres"]}
            runs = [run_pair(pair, args.scans_dir, variants, args.margin, reverse=reverse, debugger=args.debugger, **options)
                    for reverse in ((False, True) if args.reverse else (False,))]
            for index, entry in enumerate(runs):
                other = runs[1 - index] if len(runs) == 2 else {}
                if "error" in entry and "after_to_before" in other:
                    entries.append(entry)  # keep the refusal on record, then run with the other direction's fit
                    entry = run_pair(pair, args.scans_dir, variants, args.margin, reverse=bool(index), debugger=args.debugger,
                                     forced=np.linalg.inv(np.asarray(other["after_to_before"])), **options)
                entries.append(entry)
    for entry in entries:
        if "error" in entry:
            print(f"{entry['pair'][:44]:44} {entry['error']}")
            continue
        for variant in variants:
            print(line(entry, variant.name))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps({"margin_m": args.margin, "pairs": entries}), encoding="utf8")
    print(f"Results {args.out / 'results.json'}")


if __name__ == "__main__":
    main()
