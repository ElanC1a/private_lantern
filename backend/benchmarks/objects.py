"""How good are the twin's object labels? Scored against the demo rooms' furniture and hand counts.

    python -m benchmarks.objects [--scans-dir data/scans] [--out data/object-benchmark]

Demo rooms (positional): every piece of furniture in reconstruction/demo_rooms.py, before and after
layouts, is a truth box in room metres. Each scan's cached scene (<scan>/twin/v1/scene.json) is put
into room metres by fitting its reconstructed cameras to the known walk, and its objects are matched
to the truth boxes one to one. Real rooms (count-based): object_truth/*.json lists how many of each
class a room has; the scene's labels are counted against that.

Only reads the scans. Writes results.json to --out and prints a table.
"""

import argparse
import inspect
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from demo_geometry import fit_camera_path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DEFAULT_SCANS = BACKEND / "data/scans"
DEFAULT_MANIFEST = BACKEND / "data/demo_rooms/manifest.json"
DEFAULT_OUT = BACKEND / "data/object-benchmark"
TRUTH_DIR = HERE / "object_truth"
VOCABULARY = HERE / "object_vocabulary.json"
UNNAMED = "object"
MISSED = "(missed)"
SCORE_THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8)


def load_vocabulary(path: Path = VOCABULARY) -> dict:
    vocabulary = json.loads(path.read_text())
    classes = vocabulary["classes"]
    for table in ("twin_labels", "demo_types"):
        unknown = set(vocabulary[table].values()) - set(classes)
        if unknown:
            raise ValueError(f"{path.name}: {table} maps to classes not in 'classes': {sorted(unknown)}")
    return vocabulary


def target_label(label: str, vocabulary: dict) -> str:
    """The twin's label in the target vocabulary. "object" stays "object"; a twin label with no
    counterpart (book, cup, ...) stays as it is, so it can never equal a truth class."""
    return vocabulary["twin_labels"].get(label, label)


# --- truth from the demo rooms --------------------------------------------------------------


BUILDERS = ("table", "chair", "sofa", "plant")
"""demo_rooms functions that return one piece of furniture as several boxes."""
MATERIAL_TYPES = {"books": "bookcase", "cabinet": "cabinet", "crate": "crate"}
"""Single boxes whose material says what they are (the material factory's name)."""


def _loose_type(room: str, box) -> tuple[str, str]:
    """(type, group) of a box that no furniture builder made. The few that the material does not
    tell apart are named here by room and seed; anything new fails loudly instead of being guessed."""
    seed = box.seed
    if room == "lecture-hall" and 200 <= seed < 260:
        # Each of the four rows: a desk (top 20x, front panel 21x), then a seat row (seat, back, ends).
        kind = "desk-row" if seed < 220 else "seat-row"
        return kind, f"{kind}-{seed % 10}"
    if (room, seed) == ("lecture-hall", 301):
        return "lectern", "lectern"  # a cabinet material, lectern-shaped
    if (room, seed) == ("event-tent", 510):
        return "bar", "bar"
    if room == "event-tent" and 500 <= seed < 510:
        return "table", f"banquet-{seed}"  # banquet() is local to _event_tent, so it is not tagged
    factory = getattr(box.material, "__qualname__", "").split(".")[0]
    if factory in MATERIAL_TYPES:
        return MATERIAL_TYPES[factory], f"{MATERIAL_TYPES[factory]}-{seed}"
    raise ValueError(f"{room}: no furniture type for box seed {seed} ({factory}); add it to benchmarks/objects.py")


def demo_rooms_with_tags():
    """Build demo_rooms' rooms again with the furniture builders tagging the boxes they return."""
    from reconstruction import demo_rooms

    tags: dict[int, tuple[str, str]] = {}

    def tagged(name, builder):
        def wrapper(*args, **kwargs):
            boxes = builder(*args, **kwargs)
            for box in boxes:
                tags[id(box)] = (name, f"{name}-{boxes[0].seed}")
            return boxes

        return wrapper

    makers = [f for n, f in vars(demo_rooms).items()
              if n.startswith("_") and inspect.isfunction(f) and inspect.signature(f).return_annotation is demo_rooms.Room]
    originals = {name: getattr(demo_rooms, name) for name in BUILDERS}
    try:
        for name, builder in originals.items():
            setattr(demo_rooms, name, tagged(name, builder))
        rooms = {room.key: room for room in (make() for make in makers)}
    finally:
        for name, builder in originals.items():
            setattr(demo_rooms, name, builder)
    return rooms, tags


def furniture_items(room_key: str, boxes, tags: dict, vocabulary: dict) -> list[dict]:
    """One truth item per piece of furniture: the union of its boxes. Crates stacked on each other
    are one item (like the change benchmark's "stack of crates")."""
    groups: dict[str, dict] = {}
    for box in boxes:
        kind, group = tags.get(id(box)) or _loose_type(room_key, box)
        item = groups.setdefault(group, {"id": group, "type": kind, "lo": np.array(box.lo, float), "hi": np.array(box.hi, float)})
        item["lo"] = np.minimum(item["lo"], box.lo)
        item["hi"] = np.maximum(item["hi"], box.hi)
    items = list(groups.values())
    merged = True
    while merged:
        merged = False
        for a in items:
            for b in items:
                if a is not b and a["type"] == b["type"] == "crate" and _stacked(a, b):
                    a["lo"], a["hi"] = np.minimum(a["lo"], b["lo"]), np.maximum(a["hi"], b["hi"])
                    a["id"] = f"{a['id']}+{b['id'].split('-', 1)[1]}"
                    items.remove(b)
                    merged = True
                    break
            if merged:
                break
    return [{"id": i["id"], "type": i["type"], "class": vocabulary["demo_types"][i["type"]],
             "lo": i["lo"].round(4).tolist(), "hi": i["hi"].round(4).tolist()} for i in items]


def _stacked(a, b, gap: float = 0.02) -> bool:
    footprint = all(min(a["hi"][k], b["hi"][k]) - max(a["lo"][k], b["lo"][k]) > gap for k in (0, 2))
    touching = abs(a["hi"][1] - b["lo"][1]) <= gap or abs(b["hi"][1] - a["lo"][1]) <= gap
    return footprint and touching


def demo_truth(vocabulary: dict) -> dict:
    """{room: {"before": [items], "after": [items], "walk": camera centres}} for every demo room."""
    from reconstruction.demo_rooms import camera_path

    rooms, tags = demo_rooms_with_tags()
    return {key: {"before": furniture_items(key, room.before, tags, vocabulary),
                  "after": furniture_items(key, room.after, tags, vocabulary),
                  "walk": camera_path(room)[0]}
            for key, room in rooms.items()}


# --- scene objects in room metres -----------------------------------------------------------


def camera_fit(scan_dir: Path, walk: np.ndarray) -> dict:
    """fit_camera_path (shared with the alignment benchmark) plus how well the cameras fit it."""
    scale, rotation, translation = fit_camera_path(scan_dir, walk)
    cameras = json.loads((scan_dir / "cameras.json").read_text())["cameras"]
    model = np.array([c["position"] for c in cameras])
    truth = np.array([walk[int(c["name"].split("_")[1].split(".")[0])] for c in cameras])
    residual = np.linalg.norm(scale * model @ rotation.T + translation - truth, axis=1)
    up = rotation @ [0.0, 1.0, 0.0]
    return {"scale": float(scale), "rotation": np.asarray(rotation).tolist(), "translation": np.asarray(translation).tolist(),
            "cameras": len(cameras), "walk_frames": len(walk), "rms_cm": float(100 * np.sqrt((residual**2).mean())),
            "max_cm": float(100 * residual.max()), "tilt_deg": float(np.degrees(np.arccos(np.clip(up[1], -1, 1))))}


def box_corners(centre, yaw: float, size) -> np.ndarray:
    """The 8 corners of a twin box: width along yaw (x turned towards -z), height along +y."""
    c, s = math.cos(yaw), math.sin(yaw)
    axes = np.array([[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]])  # width, height, depth directions
    signs = np.array([[i, j, k] for i in (-0.5, 0.5) for j in (-0.5, 0.5) for k in (-0.5, 0.5)])
    return np.asarray(centre) + (signs * np.asarray(size)) @ axes


def scene_predictions(scene, fit: dict, vocabulary: dict) -> list[dict]:
    """Scene objects as axis-aligned boxes in room metres (the box around the moved oriented box)."""
    rotation, translation = np.asarray(fit["rotation"]), np.asarray(fit["translation"])
    predictions = []
    for obj in scene.objects:
        if obj.category != "object":
            continue
        corners = fit["scale"] * box_corners(obj.centre, obj.yaw, obj.size) @ rotation.T + translation
        predictions.append({
            "id": obj.id, "twin_label": obj.label, "label": target_label(obj.label, vocabulary),
            "confidence": round(obj.confidence, 4), "label_score": round(obj.label_scores.get(obj.label, 0.0), 4),
            "lo": corners.min(0).round(4).tolist(), "hi": corners.max(0).round(4).tolist(),
            "centre": (fit["scale"] * rotation @ np.asarray(obj.centre) + translation).round(4).tolist(),
        })
    return predictions


# --- matching and metrics -------------------------------------------------------------------


def iou(a_lo, a_hi, b_lo, b_hi) -> float:
    inter = np.prod(np.clip(np.minimum(a_hi, b_hi) - np.maximum(a_lo, b_lo), 0, None))
    union = np.prod(np.subtract(a_hi, a_lo)) + np.prod(np.subtract(b_hi, b_lo)) - inter
    return float(inter / union) if union > 0 else 0.0


def covered(inner_lo, inner_hi, outer_lo, outer_hi) -> float:
    """Share of the inner box's volume inside the outer box."""
    inter = np.prod(np.clip(np.minimum(inner_hi, outer_hi) - np.maximum(inner_lo, outer_lo), 0, None))
    volume = np.prod(np.subtract(inner_hi, inner_lo))
    return float(inter / volume) if volume > 0 else 0.0


def inside(point, lo, hi, margin: float) -> bool:
    return bool(np.all(np.asarray(point) >= np.asarray(lo) - margin) and np.all(np.asarray(point) <= np.asarray(hi) + margin))


def match(truth: list[dict], predictions: list[dict], margin: float = 0.2, min_iou: float = 0.1) -> list[tuple[int, int, float]]:
    """One to one (Hungarian). A pair may match when the boxes' 3D IoU is at least `min_iou`, or the
    prediction's centre lies in the truth box grown by `margin` metres. Among those, the most pairs
    win, then the highest total IoU. Labels play no part: matching finds the object, scoring judges
    its name. Returns (truth index, prediction index, IoU)."""
    if not truth or not predictions:
        return []
    weight = np.zeros((len(truth), len(predictions)))
    overlap = np.zeros_like(weight)
    for i, t in enumerate(truth):
        for j, p in enumerate(predictions):
            overlap[i, j] = iou(t["lo"], t["hi"], p["lo"], p["hi"])
            if overlap[i, j] >= min_iou or inside(p["centre"], t["lo"], t["hi"], margin):
                weight[i, j] = 10.0 + overlap[i, j]  # a match counts more than any IoU gain
    rows, cols = linear_sum_assignment(weight, maximize=True)
    return [(int(i), int(j), float(overlap[i, j])) for i, j in zip(rows, cols) if weight[i, j] > 0]


def score_scan(truth: list[dict], predictions: list[dict], pairs, margin: float = 0.2) -> dict:
    """Counts for one scan, and each truth item's and prediction's outcome written onto it."""
    by_truth = {i: (j, overlap) for i, j, overlap in pairs}
    by_prediction = {j: i for i, j, _ in pairs}
    metrics = {k: 0 for k in ("truth", "found", "correct", "wrong", "unnamed", "missed", "merged",
                              "predictions", "named", "extra", "extra_fragment", "extra_no_truth", "extra_named")}
    metrics["truth"], metrics["predictions"] = len(truth), len(predictions)
    confusion: dict[str, Counter] = {}
    named = []  # (outcome, confidence, label score) of every named scene object
    for i, t in enumerate(truth):
        if i in by_truth:
            j, overlap = by_truth[i]
            label = predictions[j]["label"]
            outcome = "unnamed" if label == UNNAMED else "correct" if label == t["class"] else "wrong"
            metrics["found"] += 1
            metrics[outcome] += 1
            t.update(outcome=outcome, prediction=predictions[j]["id"], predicted=label, iou=round(overlap, 3))
        else:
            label = MISSED
            metrics["missed"] += 1
            # Not found on its own, but mostly inside the box of a larger scene object (one that
            # holds several pieces of furniture, or a wall with what stands against it).
            host = next((p["id"] for p in predictions if covered(t["lo"], t["hi"], p["lo"], p["hi"]) >= 0.5), None)
            metrics["merged"] += host is not None
            t.update(outcome="missed", prediction=None, predicted=None, merged_into=host)
        confusion.setdefault(t["class"], Counter())[label] += 1
    for j, p in enumerate(predictions):
        if p["label"] != UNNAMED:
            metrics["named"] += 1
        if j in by_prediction:
            p.update(outcome=truth[by_prediction[j]]["outcome"], truth=truth[by_prediction[j]]["id"])
        else:
            near = any(iou(t["lo"], t["hi"], p["lo"], p["hi"]) > 0 or inside(p["centre"], t["lo"], t["hi"], margin) for t in truth)
            kind = "extra_fragment" if near else "extra_no_truth"
            metrics["extra"] += 1
            metrics[kind] += 1
            if p["label"] != UNNAMED:
                metrics["extra_named"] += 1
            p.update(outcome=kind, truth=None)
        if p["label"] != UNNAMED:
            named.append((p["outcome"], p["confidence"], p["label_score"]))
    metrics["confusion"] = {k: dict(v) for k, v in confusion.items()}
    metrics["named_objects"] = named
    return metrics


def combine(parts: list[dict]) -> dict:
    """Sum of per-scan metrics, with rates and the confidence summary."""
    total = {k: sum(p[k] for p in parts) for k in parts[0] if isinstance(parts[0][k], int)} if parts else {}
    confusion: dict[str, Counter] = {}
    named = []
    for p in parts:
        for cls, row in p["confusion"].items():
            confusion.setdefault(cls, Counter()).update(row)
        named += [tuple(n) for n in p["named_objects"]]
    total["confusion"] = {k: dict(v.most_common()) for k, v in sorted(confusion.items())}
    total["named_objects"] = named
    total.update(rates(total))
    total["confidence_by_outcome"] = confidence_summary(named)
    total["label_score_thresholds"] = threshold_sweep(named, total.get("correct", 0))
    return total


def rates(m: dict) -> dict:
    ratio = lambda a, b: round(a / b, 3) if b else None
    return {"found_rate": ratio(m.get("found", 0), m.get("truth", 0)),
            "name_recall": ratio(m.get("correct", 0), m.get("truth", 0)),
            "name_precision": ratio(m.get("correct", 0), m.get("named", 0)),
            "unnamed_share": ratio(m.get("unnamed", 0), m.get("found", 0))}


def confidence_summary(named: list[tuple]) -> dict:
    """Mean object confidence and mean label score of named scene objects, by outcome:
    correct, wrong (matched, other class), extra (named, but no truth object of its own)."""
    groups = {"correct": [], "wrong": [], "extra": []}
    for outcome, confidence, score in named:
        groups["extra" if outcome.startswith("extra") else outcome].append((confidence, score))
    summary = {}
    for name, values in groups.items():
        values = np.array(values) if values else np.zeros((0, 2))
        summary[name] = {"n": len(values),
                         "confidence": round(float(values[:, 0].mean()), 3) if len(values) else None,
                         "label_score": round(float(values[:, 1].mean()), 3) if len(values) else None}
    return summary


def threshold_sweep(named: list[tuple], correct_total: int) -> list[dict]:
    """Keep only names whose label score reaches t: how many named objects stay, how many of them
    are right, and how many of the right ones are kept."""
    out = []
    for t in SCORE_THRESHOLDS:
        kept = [o for o, _, s in named if s >= t]
        right = sum(o == "correct" for o in kept)
        out.append({"min_label_score": t, "named": len(kept), "correct": right,
                    "precision": round(right / len(kept), 3) if kept else None,
                    "kept_correct": round(right / correct_total, 3) if correct_total else None})
    return out


# --- real rooms: counts ---------------------------------------------------------------------


def load_count_truth(path: Path, vocabulary: dict) -> dict:
    truth = json.loads(path.read_text())
    if not isinstance(truth.get("scan"), str) or not isinstance(truth.get("objects"), dict):
        raise ValueError(f"{path}: needs \"scan\" (id) and \"objects\" ({{class: count}})")
    unknown = sorted(set(truth["objects"]) - set(vocabulary["classes"]))
    if unknown:
        raise ValueError(f"{path}: classes not in object_vocabulary.json: {unknown}")
    if any(not isinstance(n, int) or n < 0 for n in truth["objects"].values()):
        raise ValueError(f"{path}: counts must be whole numbers ≥ 0")
    return truth


def count_score(truth_counts: dict[str, int], labels: list[str], vocabulary: dict) -> dict:
    """Per class: the scene's count of that label against the hand count. A class's hits are
    min(truth, predicted); recall = hits / truth objects, precision = hits / predicted objects of
    target classes. Unnamed objects and labels outside the vocabulary are reported apart."""
    mapped = [target_label(label, vocabulary) for label in labels]
    predicted = Counter(label for label in mapped if label in vocabulary["classes"])
    classes = sorted(set(truth_counts) | set(predicted))
    per_class = {c: {"truth": truth_counts.get(c, 0), "predicted": predicted.get(c, 0),
                     "hits": min(truth_counts.get(c, 0), predicted.get(c, 0))} for c in classes}
    hits = sum(row["hits"] for row in per_class.values())
    n_truth, n_predicted = sum(truth_counts.values()), sum(predicted.values())
    return {"classes": per_class, "truth": n_truth, "predicted": n_predicted, "hits": hits,
            "count_recall": round(hits / n_truth, 3) if n_truth else None,
            "count_precision": round(hits / n_predicted, 3) if n_predicted else None,
            "unnamed": mapped.count(UNNAMED),
            "other_labels": dict(Counter(l for l in mapped if l != UNNAMED and l not in vocabulary["classes"]))}


# --- running --------------------------------------------------------------------------------


def scene_state(scan_dir: Path):
    """(scene, is current for the twin code in this checkout) or (None, None)."""
    from twin.perception import get_perception
    from twin.pipeline import load_scene, scene_is_current

    scene = load_scene(scan_dir)
    if scene is None:
        return None, None
    return scene, scene_is_current(scan_dir, get_perception())


def evaluate_demo(scans_dir: Path, manifest: dict, vocabulary: dict, margin: float, min_iou: float) -> list[dict]:
    truth = demo_truth(vocabulary)
    results = []
    for room, ids in manifest.items():
        if room not in truth:
            print(f"{room}: not a demo room in reconstruction/demo_rooms.py, skipped")
            continue
        for layout in ("before", "after"):
            scan_dir = scans_dir / ids[layout]
            record = {"room": room, "layout": layout, "scan": ids[layout]}
            scene, current = scene_state(scan_dir) if scan_dir.is_dir() else (None, None)
            if scene is None:
                record["error"] = f"no cached scene at {scan_dir / 'twin/v1/scene.json'}"
                print(f"{room} {layout}: {record['error']}")
                results.append(record)
                continue
            fit = camera_fit(scan_dir, truth[room]["walk"])
            items = [dict(item) for item in truth[room][layout]]
            predictions = scene_predictions(scene, fit, vocabulary)
            pairs = match(items, predictions, margin, min_iou)
            record.update(scene_builder=scene.builder, scene_current=current, perception=scene.perception,
                          camera_fit=fit, metrics=score_scan(items, predictions, pairs, margin), truth=items, predictions=predictions)
            results.append(record)
    return results


def evaluate_counts(scans_dir: Path, truth_dir: Path, vocabulary: dict) -> list[dict]:
    results = []
    for path in sorted(truth_dir.glob("*.json")) if truth_dir.is_dir() else []:
        if path.stem.startswith("example"):
            continue
        truth = load_count_truth(path, vocabulary)
        record = {"file": path.name, "scan": truth["scan"], "room": truth.get("room")}
        scan_dir = scans_dir / truth["scan"]
        scene, current = scene_state(scan_dir) if scan_dir.is_dir() else (None, None)
        if scene is None:
            record["error"] = f"no cached scene for scan {truth['scan']} (open its Objects tab, or call twin.pipeline.ensure_scene)"
            print(f"{path.name}: {record['error']}")
        else:
            labels = [o.label for o in scene.objects if o.category == "object"]
            record.update(scene_builder=scene.builder, scene_current=current, **count_score(truth["objects"], labels, vocabulary))
        results.append(record)
    return results


def print_report(report: dict) -> None:
    if report["total"]:
        print_demo(report)
    for room in report["real_rooms"]:
        print(f"\n{room['file']} ({room.get('room') or room['scan']})")
        if "error" in room:
            print(f"  {room['error']}")
            continue
        for cls, row in room["classes"].items():
            print(f"  {cls:12} truth {row['truth']:3}  scene {row['predicted']:3}")
        stale = "" if room["scene_current"] else "  STALE scene (built by older twin code)"
        print(f"  count recall {room['count_recall']}  precision {room['count_precision']}  unnamed {room['unnamed']}  other {room['other_labels']}{stale}")


def print_demo(report: dict) -> None:
    head =f"{'room':16}{'truth':>6}{'found':>6}{'right':>6}{'wrong':>6}{'unnamed':>8}{'missed':>7}{'merged':>7}{'extra':>6}{'named':>6}{'name P':>8}{'name R':>8}"
    print(head)
    print("-" * len(head))
    rows = list(report["rooms"].items()) + [("total", report["total"])]
    for name, m in rows:
        fmt = lambda v: "-" if v is None else f"{v:.2f}"
        print(f"{name:16}{m['truth']:6}{m['found']:6}{m['correct']:6}{m['wrong']:6}{m['unnamed']:8}{m['missed']:7}{m['merged']:7}"
              f"{m['extra']:6}{m['named']:6}{fmt(m['name_precision']):>8}{fmt(m['name_recall']):>8}")
    print("\nTruth class -> scene label (all demo scans)")
    for cls, row in report["total"]["confusion"].items():
        print(f"  {cls:10} ({sum(row.values()):2}): " + ", ".join(f"{label} {n}" for label, n in row.items()))
    print("\nNamed scene objects by outcome: mean object confidence / mean label score")
    for name, s in report["total"]["confidence_by_outcome"].items():
        if s["n"]:
            print(f"  {name:8} n={s['n']:3}  {s['confidence']:.2f} / {s['label_score']:.2f}")
    print("  min label score -> named kept, precision, share of right names kept")
    for row in report["total"]["label_score_thresholds"]:
        precision = "-" if row["precision"] is None else f"{row['precision']:.2f}"
        kept = "-" if row["kept_correct"] is None else f"{row['kept_correct']:.2f}"
        print(f"    {row['min_label_score']:.1f}: {row['named']:3}  {precision}  {kept}")
    print("\nCamera fit (scan cameras -> known walk)")
    for scan in report["demo_scans"]:
        if "camera_fit" in scan:
            fit = scan["camera_fit"]
            stale = "" if scan["scene_current"] else "  STALE scene (built by older twin code)"
            print(f"  {scan['room']:15}{scan['layout']:7}{fit['cameras']:4}/{fit['walk_frames']} cameras  rms {fit['rms_cm']:.1f} cm  "
                  f"max {fit['max_cm']:.1f} cm  tilt {fit['tilt_deg']:.2f}°{stale}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.objects", description=__doc__.split("\n\n")[0])
    parser.add_argument("--scans-dir", type=Path, default=DEFAULT_SCANS)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="demo_rooms manifest: room -> before/after scan ids")
    parser.add_argument("--truth-dir", type=Path, default=TRUTH_DIR, help="hand counts of real rooms (example*.json skipped)")
    parser.add_argument("--margin", type=float, default=0.2, help="metres a scene object's centre may lie outside a truth box")
    parser.add_argument("--min-iou", type=float, default=0.1, help="3D IoU that also counts as a match")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    vocabulary = load_vocabulary()
    manifest = json.loads(args.manifest.read_text()) if args.manifest.is_file() else {}
    if not manifest:
        print(f"No demo manifest at {args.manifest}: demo rooms skipped")
    scans = evaluate_demo(args.scans_dir, manifest, vocabulary, args.margin, args.min_iou)
    scored = [s for s in scans if "metrics" in s]
    rooms = {room: combine([s["metrics"] for s in scored if s["room"] == room]) for room in dict.fromkeys(s["room"] for s in scored)}
    report = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": {"margin_m": args.margin, "min_iou": args.min_iou, "scans_dir": str(args.scans_dir),
                     "matching": "Hungarian, one to one; eligible: 3D IoU >= min_iou or scene centre in truth box + margin; most pairs, then highest IoU"},
        "stale_scenes": [s["scan"] for s in scored if not s["scene_current"]],
        "rooms": rooms,
        "total": combine([s["metrics"] for s in scored]) if scored else {},
        "demo_scans": scans,
        "real_rooms": evaluate_counts(args.scans_dir, args.truth_dir, vocabulary),
    }
    print_report(report)
    args.out.mkdir(parents=True, exist_ok=True)
    tmp = args.out / "results.json.tmp"
    tmp.write_text(json.dumps(report, indent=1, allow_nan=False))
    tmp.replace(args.out / "results.json")
    print(f"\nResults {args.out / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
