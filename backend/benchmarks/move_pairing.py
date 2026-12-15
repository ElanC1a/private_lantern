"""Compare move-pairing variants on identical candidate clusters.

Each case is aligned and clustered once with the production defaults (as a classic pair); every
variant (VARIANTS) then pairs the very same clusters with changes.matching.match_moves. Scores:

- endpoints: every move (truth and prediction) is expanded into a disappearance at the old
  location and an appearance at the new one, then matched one to one by side and distance to
  the truth box (`--margin`), regardless of pairing.
- links: each predicted move is correct (both ends hit the two ends of one truth move) or wrong.
  Truth moves are paired, wrong (an end is in a wrong link), split (both ends found, no link),
  one end, or not found. Wrong links between interchangeable (identically shaped) truth objects
  are counted separately as `swapped_identical`.
- strict / relaxed: the existing benchmark score (`verify_changes.measures`) as a diagnostic.

With `--verify`, camera + floor verification runs on every cluster independently of pairing, and
endpoints are scored under three rules: today's (only standalone reports are verified, a link
bypasses verification), per end (each end of a link is kept or withheld on its own evidence), and
verify first (only confirmed clusters are offered to the matcher). `linkveto` keeps verify-first's
links but reports unconfirmed clusters as standalone instead of withholding them, so detection is
unchanged and only the association differs.

The seminar walks and the synthetic captures are local inputs (`--inputs`, `--captures`; see
synthetic_walks.py to generate the latter); the shipped rooms need nothing else.

    python -m benchmarks.move_pairing --cases shipped --out data/move-pairing/shipped.json
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from benchmarks.alignment import DEMOS, TRUTH, matrix, project, score, write_results
from benchmarks.verify_changes import measures, reverse_event
from changes.matching import MatchTrace, match_moves
from demo_geometry import DEMO_FRAME_COUNT, SEMINAR_WALKS, demo_walk_poses, fit_camera_path

HERE = Path(__file__).resolve().parent
INPUTS = HERE.parent / "data/overnight-inputs"
MANIFESTS = {"seminar-room-furniture": INPUTS / "seminar-furniture/manifest.json",
             "seminar-room-perimeter": INPUTS / "seminar-perimeter/manifest.json"}
SHIPPED = ["seminar-room", "lecture-hall", "student-lounge", "event-tent"]


VARIANTS = ("baseline",)
"""Matchers to compare over the same clusters. `baseline` is production. `exact-only` (production
without the fragment and ghost steps) went with the CHANGES_PARTIAL_MOVES switch on 9 Dec 2026
(its results: README.md, "Move pairing variants"). To try another matcher, add a name here and
branch on it in `run_variant`."""


# --- scoring -----------------------------------------------------------------------------------


def _box_distance(point, event_position, size):
    delta = np.abs(np.subtract(point, event_position)) - np.asarray(size) / 2
    return float(np.linalg.norm(np.maximum(delta, 0)))


def truth_endpoints(events):
    ends = []
    for k, event in enumerate(events):
        if event["kind"] == "moved":
            ends.append({"event": k, "side": "missing", "end": "old", "position": event["previous_position"], "size": event["size"]})
            ends.append({"event": k, "side": "new", "end": "new", "position": event["position"], "size": event["size"]})
        else:
            ends.append({"event": k, "side": event["kind"], "end": "only", "position": event["position"], "size": event["size"]})
    return ends


def predicted_endpoints(predictions):
    ends = []
    for k, prediction in enumerate(predictions):
        if prediction["kind"] == "moved":
            ends.append({"prediction": k, "side": "missing", "position": prediction["previous_position"], "linked": True})
            ends.append({"prediction": k, "side": "new", "position": prediction["position"], "linked": True})
        else:
            ends.append({"prediction": k, "side": prediction["kind"], "position": prediction["position"]})
    return ends


LINK_PREFERENCE = 0.05
"""Metres of box distance a move's endpoint is preferred by when several reports reach one truth
end (e.g. a chair and the floor patch under it). It never changes the number of hits."""


def match_endpoints(truth, predicted, margin):
    """One-to-one by side: most matches, then the least total distance to the truth boxes.

    Ties (several reports inside one box) go to endpoints of moves, then to the nearer box centre,
    so a link is judged at the locations it claims rather than losing an end to a fragment."""
    assignment = {}
    for side in ("missing", "new"):
        t = [k for k, end in enumerate(truth) if end["side"] == side]
        p = [k for k, end in enumerate(predicted) if end["side"] == side]
        if not t or not p:
            continue
        big = 1e6
        cost = np.full((len(p), len(t)), big)
        for a, pk in enumerate(p):
            for b, tk in enumerate(t):
                distance = _box_distance(predicted[pk]["position"], truth[tk]["position"], truth[tk]["size"])
                if distance <= margin:
                    centre = np.linalg.norm(np.subtract(predicted[pk]["position"], truth[tk]["position"]))
                    linked = "prediction" in predicted[pk] and predicted[pk].get("linked", False)
                    cost[a, b] = distance + 0.01 * centre - (LINK_PREFERENCE if linked else 0) + LINK_PREFERENCE
        for a, b in zip(*linear_sum_assignment(cost)):
            if cost[a, b] < big:
                assignment[p[a]] = t[b]
    return assignment


def endpoint_score(events, predictions, margin, *, withheld=0):
    truth = truth_endpoints(events)
    predicted = predicted_endpoints(predictions)
    assignment = match_endpoints(truth, predicted, margin)
    hit_truth = set(assignment.values())
    links = {"correct": 0, "wrong": 0, "swapped_identical": 0}
    wrong_truth_ends = set()
    correct_events = set()
    for k, prediction in enumerate(predictions):
        if prediction["kind"] != "moved":
            continue
        old, new = [a for a, end in enumerate(predicted) if end["prediction"] == k]
        t_old, t_new = assignment.get(old), assignment.get(new)
        if (t_old is not None and t_new is not None and truth[t_old]["event"] == truth[t_new]["event"]
                and truth[t_old]["end"] == "old"):
            links["correct"] += 1
            correct_events.add(truth[t_old]["event"])
            continue
        links["wrong"] += 1
        wrong_truth_ends |= {t for t in (t_old, t_new) if t is not None}
        if t_old is not None and t_new is not None:
            first, second = events[truth[t_old]["event"]], events[truth[t_new]["event"]]
            if (first["kind"] == second["kind"] == "moved" and first.get("type") is not None
                    and first.get("type") == second.get("type")):
                links["swapped_identical"] += 1
    moves = {"paired": 0, "wrong": 0, "split": 0, "one_end": 0, "none": 0}
    for k, event in enumerate(events):
        if event["kind"] != "moved":
            continue
        ends = [t for t, end in enumerate(truth) if end["event"] == k]
        found = sum(t in hit_truth for t in ends)
        if k in correct_events:
            moves["paired"] += 1
        elif any(t in wrong_truth_ends for t in ends):
            moves["wrong"] += 1
        elif found == 2:
            moves["split"] += 1
        else:
            moves["one_end" if found == 1 else "none"] += 1
    return {"hits": len(hit_truth), "misses": len(truth) - len(hit_truth),
            "false_alarms": len(predicted) - len(assignment), "withheld": withheld,
            "links": links, "moves": moves}


# --- inputs ------------------------------------------------------------------------------------


def load_shipped(room):
    scene = TRUTH[room]
    centres, _ = demo_walk_poses(room)
    points, worlds, scans = [], [], []
    for side in ("before", "after"):
        directory = DEMOS / room / side
        worlds.append(matrix(*fit_camera_path(directory, centres)))
        points.append(np.asarray(json.loads((directory / "model.json").read_text())["points"]))
        scans.append(directory)
    return {"points": points, "worlds": worlds, "events": scene["events"], "scans": scans,
            "cameras": lambda: _scan_cameras(scans, worlds)}


def _scan_cameras(scans, worlds):
    from benchmarks.camera_visibility import room_cameras

    return [room_cameras(scan, world) for scan, world in zip(scans, worlds, strict=True)]


def load_walk(room):
    if not MANIFESTS[room].is_file():
        raise SystemExit(f"{room}: no manifest at {MANIFESTS[room]} (the seminar walks are local inputs, see --inputs)")
    ids = json.loads(MANIFESTS[room].read_text())[room]
    centres, _ = SEMINAR_WALKS[room](DEMO_FRAME_COUNT)
    points, worlds, scans = [], [], []
    for side in ("before", "after"):
        directory = INPUTS / "scans" / ids[side]
        worlds.append(matrix(*fit_camera_path(directory, centres)))
        points.append(np.asarray(json.loads((directory / "room_model.json").read_text())["points"]))
        scans.append(directory)
    return {"points": points, "worlds": worlds, "events": TRUTH["seminar-room"]["events"], "scans": scans,
            "cameras": lambda: _scan_cameras(scans, worlds)}


def load_real(truth_path, scans_dir):
    """A real pair from a benchmarks.real_pairs truth file whose changes have positions (in the
    first before scan's coordinates) and sizes (metres). Reports are placed in metres with
    `to_metres` (1 for AR scans, which are also aligned as a metric pair, as api/worker.py does).
    The after scan is placed with the detector's own forward alignment: nothing better is known,
    so `translation_cm` of the reverse direction is how far the two directions disagree. Where the
    detector refuses one direction, that direction runs with the inverse of the other ("forced")."""
    from changes.alignment import Alignment, AlignmentError, align
    from models import RoomModel

    truth = json.loads(Path(truth_path).read_text(encoding="utf8"))
    ids = truth["scans"]["before"] + truth["scans"].get("after", [])  # two befores: an unchanged pair
    scans = [Path(scans_dir) / ids[0], Path(scans_dir) / ids[-1]]
    metric = all((scan / "model_info.json").is_file() for scan in scans)
    to_metres = 1.0 if metric else float(truth.get("to_metres") or 1.0)
    models = [RoomModel.model_validate_json((scan / "room_model.json").read_text()) for scan in scans]
    events = []
    for change in truth["changes"]:
        event = {"label": change["label"], "kind": change["kind"], "size": change["size"],
                 "position": (to_metres * np.asarray(change["position"])).tolist()}
        if change["kind"] == "moved":
            event["previous_position"] = (to_metres * np.asarray(change["previous_position"])).tolist()
        if change.get("type"):
            event["type"] = change["type"]
        events.append(event)
    world = np.diag([to_metres, to_metres, to_metres, 1.0])
    fits = {}
    for reverse in (False, True):
        try:
            fits[reverse] = align(*models[::-1 if reverse else 1], metric=metric)
        except AlignmentError:
            pass
    if not fits:
        raise SystemExit(f"{truth_path}: the scans cannot be aligned in either direction")
    forced = {}
    for reverse in (False, True):
        if reverse not in fits:
            other = fits[not reverse]
            forced[reverse] = Alignment(1 / other.scale, other.rotation.T, -other.rotation.T @ other.translation / other.scale)
    forward = fits.get(False) or forced[False]
    worlds = [world, world @ matrix(forward.scale, forward.rotation, forward.translation)]
    return {"points": [np.asarray(model.points) for model in models], "models": models, "metric": metric, "forced": forced,
            "worlds": worlds, "events": events, "scans": scans, "cameras": lambda: _scan_cameras(scans, worlds)}


def with_types(events):
    """Mark the shipped chairs as interchangeable: every demo chair is the same model."""
    return [{**event, "type": "chair"} if "chair" in event["label"] else event for event in events]


# --- detection ---------------------------------------------------------------------------------


def detect(case, iterations, reverse):
    from changes.alignment import AlignmentError, align
    from changes.candidates import find_clusters
    from models import RoomModel

    points, worlds, events = case["points"], case["worlds"], case["events"]
    models = case.get("models") or [RoomModel(points=p.tolist()) for p in points]
    metric = case.get("metric", False)
    if reverse:
        points, worlds, models = points[::-1], worlds[::-1], models[::-1]
        events = [reverse_event(event) for event in events]
    start = time.perf_counter()
    try:
        transform = align(*models, max_iterations=iterations, metric=metric)
    except AlignmentError:
        if reverse not in case.get("forced", {}):
            raise
        transform = case["forced"][reverse]
    align_s = time.perf_counter() - start
    found = find_clusters(*models, transform, metric=metric)
    candidates_s = time.perf_counter() - start - align_s
    after_to_world = worlds[0] @ matrix(transform.scale, transform.rotation, transform.translation)
    translation_cm = 100 * float(np.linalg.norm(after_to_world[:3, 3] - worlds[1][:3, 3]))
    return {"missing": found.missing, "new": found.new, "faded": found.faded, "metre": found.metre, "cell": found.cell,
            "events": events, "before_world": worlds[0],
            "after_to_world": after_to_world, "translation_cm": translation_cm,
            "align_s": align_s, "candidates_s": candidates_s, "forced": reverse in case.get("forced", {}),
            "cameras": (lambda: case["cameras"]()[::-1]) if reverse else case["cameras"],
            "worlds": worlds, "points": points}


def run_variant(name, detection, margin):
    trace = MatchTrace()
    start = time.perf_counter()
    changes = match_moves(detection["missing"], detection["new"], trace=trace, faded=detection["faded"],
                          metre=detection["metre"], cell=detection["cell"])
    match_s = time.perf_counter() - start
    world = detection["before_world"]
    predictions = []
    for change in changes:
        prediction = {"kind": change.kind, "position": project(change.position, world).tolist()}
        if change.previous_position is not None:
            prediction["previous_position"] = project(change.previous_position, world).tolist()
        predictions.append(prediction)
    events = detection["events"]
    strict = measures(events, [p.copy() for p in predictions], ["confirmed"] * len(predictions), margin)
    return {"predictions": predictions, "trace": trace, "match_s": match_s,
            "endpoints": endpoint_score(events, predictions, margin),
            "strict": {"hits": strict["hits"], "false_alarms": strict["false_alarms"],
                       "missed": strict["missed"], "split_moves": strict["split_moves"]}}


# --- verification (seminar walks) --------------------------------------------------------------


def cluster_verdicts(detection):
    """Combined camera + floor verdict for every candidate cluster, independent of pairing.

    Clouds and cameras are placed with the detector's own alignment for the after scan (as in
    verify_changes), cameras with their fitted walk; the verdict rule is verify_changes.verify_run's."""
    from benchmarks.verification import camera_verdict, floor_verdict
    from twin.geometry import depth_buffer

    transforms = {"before": detection["before_world"], "after": detection["after_to_world"]}
    clouds = {side: project(points, transforms[side]) for side, points in zip(("before", "after"), detection["points"])}
    cameras = dict(zip(("before", "after"), detection["cameras"](), strict=True))
    buffers = {side: [depth_buffer(camera, clouds[side], splat=0) for camera in cameras[side]] for side in cameras}
    everything = np.concatenate(list(clouds.values()))
    cell = 0.03 * np.quantile(np.linalg.norm(everything - np.median(everything, axis=0), axis=1), 0.9)
    verdicts = {}
    # A faded place (the old end of a ghost move) is judged like a missing cluster.
    for side, other, clusters in (("missing", "after", detection["missing"]), ("new", "before", detection["new"]),
                                  ("faded", "after", detection["faded"])):
        for k, cluster in enumerate(clusters):
            world = project(cluster, detection["before_world"])
            camera = camera_verdict(world, buffers[other], cell)
            floor = floor_verdict(world, tuple(clouds.values()), cell)
            supported = floor["status"] == "same local surface"
            if supported and camera["status"] == "confirmed":
                status = "uncertain"
            elif supported:
                status = "same local surface"
            else:
                status = camera["status"]
            verdicts[side, k] = status
    return verdicts


def verify_first(name, detection, verdicts, margin):
    """Pair only clusters whose own evidence confirms them; the rest are withheld."""
    keep_m = [k for k in range(len(detection["missing"])) if verdicts["missing", k] == "confirmed"]
    keep_n = [k for k in range(len(detection["new"])) if verdicts["new", k] == "confirmed"]
    faded = [cluster for k, cluster in enumerate(detection["faded"]) if verdicts["faded", k] == "confirmed"]
    filtered = {**detection, "missing": [detection["missing"][k] for k in keep_m], "new": [detection["new"][k] for k in keep_n],
                "faded": faded}
    result = run_variant(name, filtered, margin)
    withheld = len(detection["missing"]) + len(detection["new"]) - len(keep_m) - len(keep_n)
    result["endpoints"] = endpoint_score(detection["events"], result["predictions"], margin, withheld=withheld)
    # Link veto: the same links, but unconfirmed clusters stay as standalone reports (nothing withheld).
    world = detection["before_world"]
    vetoed = [p.copy() for p in result["predictions"]]
    vetoed += [{"kind": "missing", "position": project(detection["missing"][k].mean(axis=0), world).tolist()}
               for k in range(len(detection["missing"])) if k not in keep_m]
    vetoed += [{"kind": "new", "position": project(detection["new"][k].mean(axis=0), world).tolist()}
               for k in range(len(detection["new"])) if k not in keep_n]
    strict = measures(detection["events"], [p.copy() for p in vetoed], ["confirmed"] * len(vetoed), margin)
    veto = {"endpoints": endpoint_score(detection["events"], vetoed, margin),
            "strict": {k: strict[k] for k in ("hits", "false_alarms", "missed", "split_moves")}}
    return result, veto


def verified_predictions(result, verdicts, per_end):
    """Kept predictions and the number of withheld reports under one verification rule."""
    kept, withheld = [], 0
    trace = result["trace"]
    for index, (prediction, (i, j)) in enumerate(zip(result["predictions"], trace.sources, strict=True)):
        if prediction["kind"] == "moved":
            if not per_end:
                kept.append(prediction)
                continue
            old = ("missing", i) if i is not None else ("faded", trace.faded[index])
            old_ok, new_ok = verdicts[old] == "confirmed", verdicts["new", j] == "confirmed"
            if old_ok and new_ok:
                kept.append(prediction)
            elif old_ok:
                kept.append({"kind": "missing", "position": prediction["previous_position"]})
                withheld += 1
            elif new_ok:
                kept.append({"kind": "new", "position": prediction["position"]})
                withheld += 1
            else:
                withheld += 2
            continue
        key = ("missing", i) if prediction["kind"] == "missing" else ("new", j)
        if verdicts[key] == "confirmed":
            kept.append(prediction)
        else:
            withheld += 1
    return kept, withheld


# --- reporting ---------------------------------------------------------------------------------


def summarise(result):
    e = result["endpoints"]
    return {"hits": e["hits"], "misses": e["misses"], "false_alarms": e["false_alarms"], "withheld": e["withheld"],
            **{f"link_{k}": v for k, v in e["links"].items()}, **{f"move_{k}": v for k, v in e["moves"].items()},
            "strict_hits": result["strict"]["hits"], "strict_false_alarms": result["strict"]["false_alarms"],
            "relaxed_split_moves": len(result["strict"]["split_moves"])}


def evaluate_case(name, case, *, iterations, margin, variants, reverse, verify=False):
    detection = detect(case, iterations, reverse)
    row = {"case": name, "direction": "reverse" if reverse else "forward",
           "translation_cm": round(detection["translation_cm"], 2), "align_s": round(detection["align_s"], 2),
           "forced_alignment": detection["forced"],
           "candidates": [len(detection["missing"]), len(detection["new"])], "faded": len(detection["faded"]),
           "variants": {}}
    results = {}
    verdicts = cluster_verdicts(detection) if verify else None
    for variant in variants:
        result = results[variant] = run_variant(variant, detection, margin)
        row["variants"][variant] = summary = summarise(result)
        summary["match_s"] = round(result["match_s"], 3)
        if verify:
            first, veto = verify_first(variant, detection, verdicts, margin)
            summary["verified_first"] = summarise(first)
            summary["verified_linkveto"] = summarise(veto)
            for rule, per_end in (("today", False), ("per_end", True)):
                kept, withheld = verified_predictions(result, verdicts, per_end)
                score_ = endpoint_score(detection["events"], kept, margin, withheld=withheld)
                summary[f"verified_{rule}"] = summarise({"endpoints": score_, "strict": {
                    **{k: v for k, v in measures(detection["events"], [p.copy() for p in kept], ["confirmed"] * len(kept), margin).items()
                       if k in ("hits", "false_alarms", "missed", "split_moves")}}})
    return row, detection, results


def moved_ends(detection, result):
    """Per predicted move: where its ends are (room metres), the clusters' sizes and how it was paired."""
    trace, ends = result["trace"], []
    for index, (prediction, (i, j)) in enumerate(zip(result["predictions"], trace.sources, strict=True)):
        if prediction["kind"] != "moved":
            continue
        how = "ghost" if i is None else trace.tested.get((i, j), "paired")
        old = detection["faded"][trace.faded[index]] if i is None else detection["missing"][i]
        ends.append({"from": np.round(prediction["previous_position"], 2).tolist(), "to": np.round(prediction["position"], 2).tolist(),
                     "how": how, "points": [len(old), len(detection["new"][j])]})
    return ends


def debugger_report(source_results, room, detection, result, out, margin):
    """Write a copy of a benchmark results.json whose measured run uses a variant's predictions."""
    report = json.loads(Path(source_results).read_text())
    run = report["rooms"][room]["runs"].setdefault("100", {})
    predictions = [p.copy() for p in result["predictions"]]
    world = detection["before_world"]
    run.update(score(detection["events"], predictions, margin))
    run["predictions"] = predictions
    run["after_to_world"] = detection["after_to_world"].tolist()
    # The format of benchmarks.alignment.timed_run: a ghost move's old end has no "before" cluster.
    run["evidence"] = {
        "before": [project(points, world).round(5).tolist() for points in detection["missing"]],
        "after": [project(points, world).round(5).tolist() for points in detection["new"]],
        "sources": [{"before": i, "after": j} for i, j in result["trace"].sources],
        "tested": [{"before": i, "after": j, "decision": d} for (i, j), d in result["trace"].tested.items()],
    }
    run.pop("verification_summary", None)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_results(out, report)


def _debugger_run(detection, result, margin):
    predictions = [p.copy() for p in result["predictions"]]
    world = detection["before_world"]
    return {**score(detection["events"], predictions, margin), "predictions": predictions,
            "after_to_world": detection["after_to_world"].tolist(),
            "evidence": {
                "before": [project(points, world).round(5).tolist() for points in detection["missing"]],
                "after": [project(points, world).round(5).tolist() for points in detection["new"]],
                "sources": [{"before": i, "after": j} for i, j in result["trace"].sources],
                "tested": [{"before": i, "after": j, "decision": d} for (i, j), d in result["trace"].tested.items()]}}


def real_debugger_report(room, case, detection, results, variant, out, margin, iterations):
    """A results.json for the 3D debugger (Other results) from a real pair's forward run: both
    scans' points are embedded, "Saved comparison" is the production baseline and
    "<iterations> iterations" is `variant`. Positions are in metres, in the before scan's frame."""
    forward = np.linalg.inv(case["worlds"][0]) @ case["worlds"][1]
    scale = float(np.linalg.norm(forward[:3, 0]))
    capture = {"before": np.round(case["points"][0], 4).tolist(), "after": np.round(case["points"][1], 4).tolist(),
               "after_to_before": {"scale": scale, "rotation": (forward[:3, :3] / scale).tolist(),
                                   "translation": forward[:3, 3].tolist()}}
    runs = {"shipped": _debugger_run(detection, results["baseline"], margin),
            str(iterations): _debugger_run(detection, results[variant], margin)}
    report = {"iterations": [iterations], "repeats": 1, "margin_m": margin, "variant": variant,
              "rooms": {room: {"events": detection["events"], "runs": runs, "capture": capture}}}
    out.parent.mkdir(parents=True, exist_ok=True)
    write_results(out, report)


def print_row(row, variants):
    print(f"{row['case']:38} {row['direction']:7} t={row['translation_cm']:6.2f}cm cand={row['candidates']}"
          + ("  (alignment refused: forced from the other direction)" if row["forced_alignment"] else ""))
    for variant in variants:
        s = row["variants"][variant]
        line = (f"   {variant:26} ends {s['hits']}h/{s['misses']}m/{s['false_alarms']}fa  "
                f"links {s['link_correct']}ok/{s['link_wrong']}wrong({s['link_swapped_identical']} swap)  "
                f"moves paired {s['move_paired']} split {s['move_split']} wrong {s['move_wrong']} "
                f"one {s['move_one_end']} none {s['move_none']}  strict {s['strict_hits']}/{s['strict_false_alarms']}")
        for rule in ("today", "per_end", "first", "linkveto"):
            v = s.get(f"verified_{rule}")
            if v:
                line += (f"\n      verified {rule:8} ends {v['hits']}h/{v['misses']}m/{v['false_alarms']}fa "
                         f"withheld {v['withheld']} links {v['link_correct']}ok/{v['link_wrong']}wrong "
                         f"strict {v['strict_hits']}/{v['strict_false_alarms']}")
        print(line, flush=True)


def main():
    global INPUTS
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", nargs="+", default=["shipped", "walks"],
                        help="shipped, walks, a shipped room, a seminar walk, synthetic:<case> / synthetic:all, "
                             "or real:<truth.json> (with --scans-dir)")
    parser.add_argument("--scans-dir", type=Path, help="directory of the scan directories a real:<truth.json> names")
    parser.add_argument("--variants", nargs="+", default=list(VARIANTS), choices=list(VARIANTS))
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--margin", type=float, default=0.2)
    parser.add_argument("--directions", nargs="+", default=["forward", "reverse"], choices=["forward", "reverse"])
    parser.add_argument("--verify", action="store_true", help="camera + floor verification of every cluster")
    parser.add_argument("--captures", type=Path, default=HERE.parent / "data/overnight-B/captures",
                        help="directory of synthetic_walks captures (generated there when missing)")
    parser.add_argument("--inputs", type=Path, default=INPUTS,
                        help="directory with seminar-{furniture,perimeter}/manifest.json, scans/ and perimeter-benchmark/")
    parser.add_argument("--out", type=Path, required=True, help="JSON file for all rows")
    parser.add_argument("--debugger", nargs=2, metavar=("VARIANT", "OUT"),
                        help="also write a debugger-readable results.json for VARIANT: the forward perimeter walk, "
                             "or the forward run of a real pair (give one real case; needs baseline among --variants)")
    args = parser.parse_args()
    INPUTS = args.inputs
    MANIFESTS.update({"seminar-room-furniture": INPUTS / "seminar-furniture/manifest.json",
                      "seminar-room-perimeter": INPUTS / "seminar-perimeter/manifest.json"})

    names = []
    for item in args.cases:
        names += SHIPPED if item == "shipped" else list(SEMINAR_WALKS) if item == "walks" else [item]
    if any(n.startswith("synthetic:") for n in names):
        from benchmarks import synthetic_walks
    rows = []
    for name in names:
        if name.startswith("synthetic:"):
            key = name.split(":", 1)[1]
            keys = [k for k in synthetic_walks.CASES if not synthetic_walks.CASES[k].get("reserved")] if key == "all" else [key]
            cases = [(f"synthetic:{k}", synthetic_walks.load_case(k, args.captures)) for k in keys]
        elif name.startswith("real:"):
            path = Path(name.split(":", 1)[1])
            cases = [(f"real:{path.stem}", load_real(path, args.scans_dir))]
        elif name in SEMINAR_WALKS:
            cases = [(name, {**load_walk(name), "events": with_types(TRUTH["seminar-room"]["events"])})]
        else:
            case = load_shipped(name)
            cases = [(name, {**case, "events": with_types(case["events"])})]
        for label, case in cases:
            for direction in args.directions:
                verify = args.verify
                row, detection, results = evaluate_case(label, case, iterations=args.iterations, margin=args.margin,
                                                        variants=args.variants, reverse=direction == "reverse", verify=verify)
                rows.append(row)
                row["moved_ends"] = {variant: moved_ends(detection, results[variant]) for variant in args.variants}
                print_row(row, args.variants)
                if args.debugger and label == "seminar-room-perimeter" and direction == "forward":
                    debugger_report(INPUTS / "perimeter-benchmark/results.json", label, detection,
                                    results[args.debugger[0]], Path(args.debugger[1]), args.margin)
                if args.debugger and label.startswith("real:") and direction == "forward":
                    real_debugger_report(label.split(":", 1)[1], case, detection, results, args.debugger[0],
                                         Path(args.debugger[1]), args.margin, args.iterations)
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps({"iterations": args.iterations, "margin_m": args.margin, "rows": rows}, indent=1))
    totals = {}
    for row in rows:
        for variant, s in row["variants"].items():
            total = totals.setdefault(variant, {})
            for key, value in s.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool) and key != "match_s":
                    total[key] = total.get(key, 0) + value
    print("\nTotals")
    for variant, total in totals.items():
        print(f"   {variant:26} ends {total['hits']}h/{total['misses']}m/{total['false_alarms']}fa  links "
              f"{total['link_correct']}ok/{total['link_wrong']}wrong({total['link_swapped_identical']} swap)  "
              f"split {total['move_split']}  strict {total['strict_hits']}/{total['strict_false_alarms']}")
    args.out.write_text(json.dumps({"iterations": args.iterations, "margin_m": args.margin, "rows": rows, "totals": totals}, indent=1))


if __name__ == "__main__":
    main()
