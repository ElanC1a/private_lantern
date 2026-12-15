"""Opt-in experiment: verify every change endpoint on its own evidence and score endpoints.

Today's benchmark (verify_changes.py) verifies only standalone `new` / `missing` reports and
confirms both ends of every inferred move unchecked. Here each end is tested on its own
cluster, whether or not the matcher linked it, and the result is scored twice:

* detection: every truth move becomes an old (`missing`) and a new (`new`) endpoint, every
  reported move likewise; endpoints are matched one-to-one by side and box distance;
* association: correct, wrong and unresolved move links, counted separately.

Nothing here changes the production detector or the defaults of benchmarks.verification.

The detector may report a move whose old end is a "faded" place rather than a `missing` cluster
(changes/matching.py). benchmarks.alignment.timed_run does not save those points, so
`attach_faded` recomputes them with the detector's own code; an end without saved points cannot
be verified and is withheld under `scope=endpoints`.
"""

import argparse
import json
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from benchmarks.verification import VerificationOptions, _independent_support, _largest_patch
from twin.geometry import PERSIST_TOLERANCE_M, depth_buffer


@dataclass(frozen=True)
class EndpointOptions(VerificationOptions):
    """Today's camera rule plus opt-in knobs. Defaults reproduce benchmarks.verification."""

    window: int = 2
    """Half-width of the depth neighbourhood in quarter-resolution pixels (2 = 5×5)."""
    splat: int = 0
    """Splat radius when building the opposite scan's depth buffers."""
    floor_residual: bool = False
    """Mixed floor/object rule: drop points the local floor explains, verify the residual."""
    patch_cells: int = 1
    """Connectivity reach of the support patch in clustering cells (1 = today's 26-neighbours)."""
    independence: str = "point"
    """point: each point free from two views >= min_angle_deg apart (today).
    patch: each point free in >= 2 views, and the connected patch as a whole free from two
    views >= min_angle_deg apart, each clearing at least `patch_view_fraction` of the patch."""
    patch_view_fraction: float = 0.2


SIDE_OF = {"new": ("after", "before"), "missing": ("before", "after")}
"""Endpoint kind -> (scan holding its cluster, scan whose cameras test it)."""


# --- camera evidence ---------------------------------------------------------------------------


def camera_stages(points, buffers, cell, options=EndpointOptions()):
    """camera_verdict with a per-stage survivor count for each point.

    With default options the verdict equals benchmarks.verification.camera_verdict.
    """
    n = len(points)
    directions, free_views, same_views = [], [], []
    in_frame = np.zeros(n, bool)
    known, coherent_any, free_count = in_frame.copy(), in_frame.copy(), np.zeros(n, int)
    near = in_frame.copy()
    centre = points.mean(axis=0)
    offsets = np.arange(-options.window, options.window + 1)
    for camera, buffer in buffers:
        pixels, depth = camera.project(points)
        inside = camera.inside(pixels, depth, margin=options.window)
        if inside.mean() < 0.05:
            continue
        in_frame |= inside
        x, y = pixels[inside].astype(int).T
        neighbourhood = buffer[y[:, None, None] + offsets[:, None], x[:, None, None] + offsets]
        valid = np.isfinite(neighbourhood)
        first = neighbourhood.min(axis=(1, 2))
        last = np.where(valid, neighbourhood, -np.inf).max(axis=(1, 2))
        z = depth[inside]
        tolerance = PERSIST_TOLERANCE_M + 0.03 * z
        known[inside] |= valid.any(axis=(1, 2))
        near[inside] |= first < z - tolerance
        coherent = (last <= first + tolerance) & (valid.sum(axis=(1, 2)) >= options.min_depth_pixels)
        coherent_any[inside] |= coherent
        free = np.zeros(n, bool)
        same = free.copy()
        free[inside] = coherent & (first > z + tolerance)
        same[inside] = coherent & (first >= z - tolerance) & (last <= z + tolerance)
        free_count += free
        direction = camera.centre - centre
        distance = np.linalg.norm(direction)
        if distance and (free.any() or same.any()):
            directions.append(direction / distance)
            free_views.append(free)
            same_views.append(same)
    free = _independent_support(directions, free_views, options.min_angle_deg, n)
    same = _independent_support(directions, same_views, options.min_angle_deg, n)
    required = max(options.min_patch_points, int(np.ceil(options.min_patch_fraction * n)))
    if options.independence == "patch":
        agreed, largest = _patch_independence(points, directions, free_views, same, cell * options.patch_cells,
                                              options, required)
    else:
        agreed = free & ~same
        largest = _largest_patch(points[agreed], cell * options.patch_cells)
    stages = {"points": n, "in_frame": int(in_frame.sum()), "any_depth": int(known.sum()),
              "coherent_depth": int(coherent_any.sum()), "free_1_view": int((free_count >= 1).sum()),
              "free_2_views": int((free_count >= 2).sum()), "free_separated": int(free.sum()),
              "not_same": int(agreed.sum()), "largest_patch": int(largest), "required": int(required),
              "blocked_any": int(near.sum())}
    return {"status": "confirmed" if largest >= required else "uncertain", "stages": stages,
            "supported_points": int(agreed.sum()), "largest_patch": int(largest), "required_points": int(required)}


def _patch_labels(points, cell):
    """Connected-component label per point, 26-neighbour cells as in _largest_patch."""
    cells = np.floor(points / cell).astype(int)
    keys = list(map(tuple, cells))
    owner = {}
    offsets = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]
    occupied = set(keys)
    label = 0
    for seed in occupied:
        if seed in owner:
            continue
        owner[seed] = label
        stack = [seed]
        while stack:
            x, y, z = stack.pop()
            for dx, dy, dz in offsets:
                neighbour = (x + dx, y + dy, z + dz)
                if neighbour in occupied and neighbour not in owner:
                    owner[neighbour] = label
                    stack.append(neighbour)
        label += 1
    return np.array([owner[key] for key in keys], dtype=int)


def _patch_independence(points, directions, free_views, same, cell, options, required):
    """Move the two-direction test from each point to the connected patch.

    A point is a candidate when at least two views see past it and no independent pair sees a
    surface at its depth. A connected patch of candidates is confirmed when two views at least
    `min_angle_deg` apart each see past at least `patch_view_fraction` of it.
    """
    n = len(points)
    if len(free_views) < 2:
        return np.zeros(n, bool), 0
    views = np.asarray(free_views)
    candidate = (views.sum(axis=0) >= 2) & ~same
    if not candidate.any():
        return candidate, 0
    directions = np.asarray(directions)
    labels = np.full(n, -1)
    labels[candidate] = _patch_labels(points[candidate], cell)
    best = 0
    cos_limit = np.cos(np.deg2rad(options.min_angle_deg))
    for label in np.unique(labels[candidate]):
        members = labels == label
        size = int(members.sum())
        if size <= best:
            continue
        clearing = views[:, members].sum(axis=1) >= max(1, int(np.ceil(options.patch_view_fraction * size)))
        if clearing.sum() < 2:
            continue
        chosen = directions[clearing]
        if np.triu(chosen @ chosen.T <= cos_limit, 1).any():
            best = size
    return candidate, best


def floor_support_mask(points, clouds, cell):
    """Per-point version of floor_verdict: True where both scans support the same local surface."""
    from benchmarks.verification import _local_surface

    radius, tolerance = 3 * cell, 0.30 * cell
    local = [c[np.all((c >= points.min(axis=0) - radius) & (c <= points.max(axis=0) + radius), axis=1)]
             for c in clouds]
    mask = np.zeros(len(points), bool)
    for i, point in enumerate(points):
        first, second = (_local_surface(point, cloud, radius, tolerance) for cloud in local)
        mask[i] = (first is not None and second is not None and abs(first[2] - second[2]) <= tolerance
                   and np.linalg.norm(first[:2] - second[:2]) <= tolerance / radius)
    return mask


# --- verifiers ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Variant:
    name: str
    verifier: str = "none"
    """none | camera | floor | combined (camera unless the floor explains the whole cluster)."""
    scope: str = "standalone"
    """standalone: today's benchmark, moves pass unchecked; endpoints: every end on its own."""
    options: EndpointOptions = EndpointOptions()


def verify_cluster(points, kind, context, variant):
    """Status and diagnostics for one endpoint cluster."""
    points = np.asarray(points)
    options = variant.options
    other = SIDE_OF[kind][1]
    record = {}
    floor_mask = None
    if variant.verifier in ("floor", "combined") or options.floor_residual:
        cache = context.setdefault("floor_cache", {}) if isinstance(context, dict) else {}
        key = hash(points.tobytes())
        if key not in cache:
            cache[key] = floor_support_mask(points, context["clouds"], context["cell"])
        floor_mask = cache[key]
        record["floor"] = {"supported_points": int(floor_mask.sum()), "point_count": len(points)}
    floor_whole = floor_mask is not None and floor_mask.all()
    if variant.verifier == "floor":
        record["status"] = "same local surface" if floor_whole else "confirmed"
        return record
    tested = points
    if options.floor_residual and floor_mask is not None and floor_mask.any() and not floor_whole:
        # Mixed floor/object cluster: judge only the residual above the locally supported floor.
        tested = points[~floor_mask]
        record["residual_points"] = len(tested)
    camera = camera_stages(tested, context["buffers"](other, options.splat), context["cell"], options)
    record["camera"] = camera
    if variant.verifier == "camera":
        record["status"] = camera["status"]
    elif floor_whole:
        record["status"] = "uncertain" if camera["status"] == "confirmed" else "same local surface"
    else:
        record["status"] = camera["status"]
    if options.floor_residual and len(tested) < options.min_patch_points:
        record["status"] = "same local surface" if floor_whole else "uncertain"
    return record


# --- endpoints and scoring ----------------------------------------------------------------------


def truth_endpoints(events):
    ends = []
    for event in events:
        if event["kind"] == "moved":
            ends.append({"label": event["label"], "end": "old", "kind": "missing",
                         "position": event["previous_position"], "size": event["size"]})
            ends.append({"label": event["label"], "end": "new", "kind": "new",
                         "position": event["position"], "size": event["size"]})
        else:
            ends.append({"label": event["label"], "end": event["kind"], "kind": event["kind"],
                         "position": event["position"], "size": event["size"]})
    return ends


def predicted_endpoints(predictions, sources):
    """Expand every report, moves included, into endpoints that point at their own cluster.

    `store` names the evidence list that holds the end's points: `before`, `after`, or `faded`
    for the old end of a move from a faded place (None when its points were not saved).
    """
    ends = []
    for index, (prediction, source) in enumerate(zip(predictions, sources, strict=True)):
        if prediction["kind"] == "moved":
            store, cluster = "before", source["before"]
            if cluster is None:  # partial move from a faded place: no `missing` cluster behind it
                store, cluster = ("faded", source["faded"]) if source.get("faded") is not None else (None, None)
            ends.append({"report": index, "kind": "missing", "position": prediction["previous_position"],
                         "store": store, "cluster": cluster, "linked": True})
            ends.append({"report": index, "kind": "new", "position": prediction["position"],
                         "store": "after", "cluster": source["after"], "linked": True})
        else:
            side = SIDE_OF[prediction["kind"]][0]
            ends.append({"report": index, "kind": prediction["kind"], "position": prediction["position"],
                         "store": side, "cluster": source[side], "linked": False})
    return ends


def attach_faded(run, models, before_world):
    """Add the points of faded places used as a move's old end to a fresh run's evidence.

    Recomputes the detector's clusters with its saved alignment (changes.find_clusters and
    match_moves, default options, as benchmarks.alignment.timed_run) and checks that they are the
    clusters the run reported. Returns the number of moves from a faded place.
    """
    from benchmarks.alignment import project
    from changes.alignment import Alignment
    from changes.candidates import find_clusters
    from changes.matching import MatchTrace, match_moves

    evidence = run["evidence"]
    ghosts = [i for i, (p, s) in enumerate(zip(run["predictions"], evidence["sources"], strict=True))
              if p["kind"] == "moved" and s["before"] is None]
    if not ghosts:
        return 0
    relative = np.linalg.inv(before_world) @ np.asarray(run["after_to_world"])
    scale = float(np.cbrt(np.linalg.det(relative[:3, :3])))
    found = find_clusters(*models, Alignment(scale, relative[:3, :3] / scale, relative[:3, 3]))
    trace = MatchTrace()
    match_moves(found.missing, found.new, trace=trace, faded=found.faded, metre=found.metre, cell=found.cell)
    if [{"before": i, "after": j} for i, j in trace.sources] != evidence["sources"]:
        raise RuntimeError("Recomputed clusters differ from the run's evidence.")
    evidence["faded"] = [project(points, before_world).round(5).tolist() for points in found.faded]
    for index in ghosts:
        evidence["sources"][index]["faded"] = trace.faded[index]
    return len(ghosts)


def box_distance(truth, position):
    delta = np.abs(np.subtract(truth["position"], position)) - np.asarray(truth["size"]) / 2
    return float(np.linalg.norm(np.maximum(delta, 0)))


def match_endpoints(truth, predicted, margin):
    """One-to-one by side and location: most matches, then least total box distance."""
    if not truth or not predicted:
        return {}
    big = 1e6
    cost = np.full((len(truth), len(predicted)), big)
    for i, t in enumerate(truth):
        for j, p in enumerate(predicted):
            if t["kind"] == p["kind"]:
                d = box_distance(t, p["position"])
                if d <= margin:
                    cost[i, j] = d
    rows, cols = linear_sum_assignment(cost)
    return {int(j): int(i) for i, j in zip(rows, cols) if cost[i, j] < big}


def score_endpoints(events, ends, kept, margin):
    """Detection and association tallies for the endpoints flagged in `kept`."""
    truth = truth_endpoints(events)
    everything = match_endpoints(truth, ends, margin)
    shown = [j for j, keep in enumerate(kept) if keep]
    matched = {shown[j]: i for j, i in match_endpoints(truth, [ends[j] for j in shown], margin).items()}
    withheld = [j for j, keep in enumerate(kept) if not keep]
    detection = {"hits": len(matched), "misses": len(truth) - len(matched),
                 "false_alarms": len(shown) - len(matched), "withheld": len(withheld),
                 "withheld_true": sum(j in everything for j in withheld),
                 "hit_ends": sorted(f"{truth[i]['label']}:{truth[i]['end']}" for i in matched.values()),
                 "missed_ends": sorted(f"{t['label']}:{t['end']}" for i, t in enumerate(truth)
                                       if i not in matched.values())}
    # A link survives only if both of its ends are still shown.
    links = {}
    for j, end in enumerate(ends):
        if end["linked"]:
            links.setdefault(end["report"], []).append(j)
    correct = wrong = 0
    linked_labels = set()
    for pair in links.values():
        if not all(kept[j] for j in pair):
            continue
        targets = [truth[matched[j]] if j in matched else None for j in pair]
        if all(targets) and targets[0]["label"] == targets[1]["label"] and {t["end"] for t in targets} == {"old", "new"}:
            correct += 1
            linked_labels.add(targets[0]["label"])
        else:
            wrong += 1
    unresolved = one_end = 0
    hit = {(truth[i]["label"], truth[i]["end"]) for i in matched.values()}
    for event in events:
        if event["kind"] != "moved" or event["label"] in linked_labels:
            continue
        found = ((event["label"], "old") in hit) + ((event["label"], "new") in hit)
        unresolved += found == 2
        one_end += found == 1
    association = {"correct": correct, "wrong": wrong, "unresolved_both_ends": unresolved,
                   "one_end_only": one_end, "truth_moves": sum(e["kind"] == "moved" for e in events),
                   "links_shown": sum(all(kept[j] for j in pair) for pair in links.values())}
    return detection, association


def strict_diagnostics(events, predictions, ends, kept, margin):
    """Existing strict score (benchmarks.alignment.score via verify_changes.measures) on the shown reports.

    A move whose ends were split by verification is shown as its surviving standalone end(s).
    """
    from benchmarks.verify_changes import measures

    shown = []
    for index, prediction in enumerate(predictions):
        mine = [j for j, end in enumerate(ends) if end["report"] == index]
        if prediction["kind"] == "moved" and all(kept[j] for j in mine):
            shown.append(prediction)
        else:
            shown.extend({"kind": ends[j]["kind"], "position": ends[j]["position"]} for j in mine if kept[j])
    summary = measures(events, [dict(p) for p in shown], ["confirmed"] * len(shown), margin)
    return {"hits": summary["hits"], "false_alarms": summary["false_alarms"], "split_moves": summary["split_moves"]}


def evaluate_variant(run, events, context, variant, margin):
    predictions, evidence = run["predictions"], run["evidence"]
    ends = predicted_endpoints(predictions, evidence["sources"])
    kept, records = [], []
    for end in ends:
        check = variant.verifier != "none" and (variant.scope == "endpoints" or not end["linked"])
        if not check:
            kept.append(True)
            records.append(None)
            continue
        if end["store"] is None:  # the old end of a move from a faded place, points not saved
            record = {"status": "uncertain", "reason": "no saved points for this end"}
        else:
            record = verify_cluster(evidence[end["store"]][end["cluster"]], end["kind"], context, variant)
        kept.append(record["status"] == "confirmed")
        records.append(record)
    detection, association = score_endpoints(events, ends, kept, margin)
    strict = strict_diagnostics(events, predictions, ends, kept, margin)
    return {"detection": detection, "association": association, "strict": strict,
            "ends": [{**end, "kept": keep, "verification": record}
                     for end, keep, record in zip(ends, kept, records, strict=True)]}


# --- inputs ------------------------------------------------------------------------------------


def make_context(inputs, transforms, cameras_for):
    from benchmarks.alignment import project

    clouds = {side: project(inputs[side][1], transforms[side]) for side in ("before", "after")}
    points = np.concatenate(list(clouds.values()))
    cell = 0.03 * np.quantile(np.linalg.norm(points - np.median(points, axis=0), axis=1), 0.9)
    cache = {}

    def buffers(side, splat=0):
        if (side, splat) not in cache:
            cache[(side, splat)] = [depth_buffer(camera, clouds[side], splat=splat) for camera in cameras_for(side)]
        return cache[(side, splat)]

    return {"clouds": (clouds["before"], clouds["after"]), "cell": cell, "buffers": buffers}


def load_case(results, room_name, manifest=None, run_key="100", fresh=False, reverse=False):
    """The run, truth and verification context exactly as verify_changes builds them."""
    from benchmarks.alignment import TRUTH, matrix, timed_run
    from benchmarks.camera_visibility import room_cameras, scan_inputs, scan_to_world
    from benchmarks.verify_changes import SIDES, reverse_event, reverse_replay
    from demo_geometry import DEMO_FRAME_COUNT, SEMINAR_WALKS, demo_walk_poses, fit_camera_path

    report = json.loads(Path(results).read_text())
    room = report["rooms"][room_name]
    inputs, saved = scan_inputs(room_name, room, Path(manifest) if manifest else None)
    events = room["events"]
    if not fresh:
        run = room["runs"][run_key]
        transforms = scan_to_world(room, run, saved)
    if reverse:
        inputs = {side: inputs[other] for side, other in zip(SIDES, reversed(SIDES), strict=True)}
        events = [reverse_event(event) for event in events]
        if not fresh:
            transforms = {"before": transforms["after"], "after": transforms["before"]}
            run = reverse_replay(run)
    if fresh:
        from models import RoomModel

        if room_name in SEMINAR_WALKS:
            centres, _ = SEMINAR_WALKS[room_name](DEMO_FRAME_COUNT)
        else:
            scene = TRUTH[room_name]
            centres, _ = demo_walk_poses(room_name)
        worlds = [matrix(*fit_camera_path(Path(inputs[side][0]), centres)) for side in SIDES]
        models = [RoomModel(points=inputs[side][1]) for side in SIDES]
        run = timed_run(models, int(run_key), 1, *worlds, events, report["margin_m"])
        if "error" in run:
            raise ValueError(run["error"])
        attach_faded(run, models, worlds[0])
        transforms = {"before": worlds[0], "after": np.asarray(run["after_to_world"])}
    context = make_context(inputs, transforms, lambda side: room_cameras(inputs[side][0], transforms[side]))
    return report, room, run, events, context


VARIANTS = {
    "baseline": Variant("baseline"),
    "today": Variant("today", "combined", "standalone"),
    "camera-today": Variant("camera-today", "camera", "standalone"),
    "endpoints": Variant("endpoints", "combined", "endpoints"),
    "relaxed": Variant("relaxed", "combined", "standalone",
                       EndpointOptions(min_angle_deg=4, min_depth_pixels=2, min_patch_fraction=0.10)),
    "endpoints-relaxed": Variant("endpoints-relaxed", "combined", "endpoints",
                                 EndpointOptions(min_angle_deg=4, min_depth_pixels=2, min_patch_fraction=0.10)),
}


def variant_from_spec(spec):
    """name or name:key=value,key=value over a registered variant."""
    name, _, overrides = spec.partition(":")
    variant = VARIANTS[name]
    if not overrides:
        return variant
    fields = {}
    for item in overrides.split(","):
        key, value = item.split("=")
        if key in ("verifier", "scope"):
            variant = replace(variant, **{key: value})
            continue
        current = getattr(variant.options, key)
        fields[key] = (value.lower() in ("1", "true", "yes")) if isinstance(current, bool) else type(current)(value)
    return replace(variant, name=spec, options=replace(variant.options, **fields))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path)
    parser.add_argument("--room", required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--run", default="100")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--variants", nargs="+", default=["baseline", "today", "endpoints", "relaxed"],
                        help="registered names, optionally name:key=value,... overrides")
    parser.add_argument("--trace", action="store_true", help="print per-stage camera survivors per endpoint")
    parser.add_argument("--json", type=Path, help="append one JSON line per variant to this file")
    parser.add_argument("--output", type=Path, help="debugger-readable results.json for the first verified variant")
    parser.add_argument("--case", help="case label for the JSON lines")
    args = parser.parse_args()
    start = time.perf_counter()
    report, room, run, events, context = load_case(args.results, args.room, args.manifest, args.run,
                                                   args.fresh, args.reverse)
    margin = report["margin_m"]
    lines = []
    for spec in args.variants:
        variant = variant_from_spec(spec)
        result = evaluate_variant(run, events, context, variant, margin)
        d, a, s = result["detection"], result["association"], result["strict"]
        print(f"{variant.name:28} ends {d['hits']} hit {d['misses']} miss {d['false_alarms']} FA "
              f"{d['withheld']} withheld ({d['withheld_true']} true) | links {a['correct']} ok {a['wrong']} wrong "
              f"{a['unresolved_both_ends']} split {a['one_end_only']} one-end | strict {s['hits']}/{s['false_alarms']}")
        if args.trace:
            for end in result["ends"]:
                v = end["verification"]
                if not v:
                    continue
                cam = v.get("camera", {}).get("stages", {})
                print(f"   report#{end['report'] + 1} {end['kind']:7} {'kept' if end['kept'] else 'held':4} "
                      f"{v['status']:18} floor {v.get('floor', {}).get('supported_points', '-')} "
                      + " ".join(f"{k}={cam[k]}" for k in cam))
        lines.append({"case": args.case or f"{args.room}{' fresh' if args.fresh else ''}{' reverse' if args.reverse else ''}",
                      "room": args.room, "fresh": args.fresh, "reverse": args.reverse, "variant": variant.name,
                      "options": asdict(variant.options), "verifier": variant.verifier, "scope": variant.scope,
                      "detection": d, "association": a, "strict": s})
        if args.output and variant.verifier != "none" and not args.reverse:
            write_debug_report(args.output, report, room, run, result, variant, args.run)
            args.output = None
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        with args.json.open("a", encoding="utf8") as handle:
            for line in lines:
                handle.write(json.dumps(line) + "\n")
    print(f"elapsed {time.perf_counter() - start:.1f}s")


def write_debug_report(path, report, room, run, result, variant, run_key):
    """Annotate the run like verify_changes --output, for Other results in the 3D debugger.

    The debugger shows one verdict per report. A move is shown as withheld when either of its
    ends is withheld; each end's own verdict is kept under `endpoint_verification`.
    """
    from benchmarks.alignment import write_results
    from benchmarks.verify_changes import measures

    run = json.loads(json.dumps(run))
    predictions = run["predictions"]
    modes = {mode: ["confirmed"] * len(predictions) for mode in ("camera", "floor", "combined")}
    for end in result["ends"]:
        verdict = end["verification"]
        if verdict is None:
            continue
        index = end["report"]
        source = run["evidence"]["sources"][index]
        camera = verdict.get("camera", {})
        points = camera.get("stages", {}).get("points", verdict.get("floor", {}).get("point_count", 0))
        floor = verdict.get("floor", {"supported_points": 0, "point_count": points})
        floor_status = "same local surface" if floor["supported_points"] == floor["point_count"] and points else "unresolved"
        reason = f"endpoint experiment {variant.name}, {end['kind']} end"
        entry = {"camera": {"status": camera.get("status", "uncertain"), "reason": reason, "point_count": points,
                            **{k: camera.get(k) for k in ("supported_points", "largest_patch", "required_points")}},
                 "floor": {"status": floor_status, **floor},
                 "combined": {"status": verdict["status"], "reason": reason}}
        source.setdefault("endpoint_verification", {})[end["kind"]] = entry
        previous = source.get("verification")
        if previous is None or previous["combined"]["status"] == "confirmed":
            source["verification"] = entry
        for mode, status in (("camera", entry["camera"]["status"]), ("combined", verdict["status"]),
                             ("floor", "same local surface" if floor_status == "same local surface" else "confirmed")):
            if status != "confirmed" and modes[mode][index] == "confirmed":
                modes[mode][index] = status
    summary = {"baseline": measures(run["events"] if "events" in run else room["events"],
                                    [dict(p) for p in predictions], ["confirmed"] * len(predictions), report["margin_m"])}
    for mode, statuses in modes.items():
        summary[mode] = measures(room["events"], [dict(p) for p in predictions], statuses, report["margin_m"])
    run["verification_summary"] = summary
    run["endpoint_summary"] = {"variant": variant.name, "options": asdict(variant.options), "scope": variant.scope,
                               "detection": result["detection"], "association": result["association"],
                               "strict": result["strict"]}
    out = json.loads(json.dumps(report))
    target = next(name for name, value in report["rooms"].items() if value is room)
    out["rooms"][target]["runs"][run_key] = run
    path.parent.mkdir(parents=True, exist_ok=True)
    write_results(path, out)


if __name__ == "__main__":
    main()
