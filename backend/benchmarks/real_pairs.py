"""Score both change detectors on real scan pairs against truth written from paper notes.

From `backend/`:

    .venv/bin/python -m benchmarks.real_pairs --truth benchmarks/real_truth --scans-dir data/scans \
        [--detectors changes twin] [--out data/real-pairs-benchmark]

One truth file per room (template: `benchmarks/real_truth/example.json`; files named example*
are skipped when --truth is a directory):

    room        name, as on the paper sheet
    scans       {"before": [id, id], "after": [id]}: scan ids (the hex characters in /scans/<id>: 64, or 32 before 9 Dec 2026);
                the two befores are filmed with nothing changed in between
    changes     what changed between the befores and the after, one entry per object:
                  kind       moved | rotated | missing | new
                  label      what it is ("chair", "backpack", "bin"); the twin's words where it has one
                  distance_m moved: how far its centre went (tiles × tile size, or a tape)
                  degrees    rotated: how far it turned
                  note       free text ("window row, 3rd chair → by the door")
                  position, previous_position, size   optional [x, y, z] in the first before
                             scan's coordinates (where it is / was, and its box), e.g. clicked in
                             the viewer later; previous_position only for a move
    objects     optional {"chair": 24, "table": 6}: what is in the room, compared with what the
                twin finds in the first before scan
    to_metres   optional: metres per model unit of the first before scan, if known (AR scans are
                in metres; classic scans use the twin's estimate from the phone's height, ±15%)
    notes       optional free text

Pairs per room: before 1 → before 2 (nothing changed: only false alarms are counted), and every
before → every after (the noted changes).

Detectors:
- `changes`: Robin's point-level detector (`changes.compare`, as `api/worker.py` runs it on the two
  `room_model.json` files). Reports moved, missing and new. It has no rotation output: a noted
  rotation is listed as not scorable for it, never counted as missed.
- `twin`: the object-level twin (`twin.compare.compare_scans`, as `api/twin.py` runs it). It writes
  its scene cache under `<scan>/twin/v1/`, so point `--scans-dir` at a copy if that matters.
  Statuses map onto the truth kinds: moved → moved, rotated → rotated, added → new,
  removed → missing, modified → modified (no truth kind: a false alarm). possibly_occluded,
  not_observed and uncertain are abstentions, counted apart (neither hit nor false alarm);
  unchanged objects are not reports.

Two scoring modes per pair:
- `counts` (no positions in the truth): a report is a hit when its kind matches a noted change,
  and its label for the twin (truth label in the twin's words, or the twin's unlabelled "object"),
  and for a move its distance (within --distance-tolerance), for a rotation its angle
  (--angle-tolerance), when both sides give one. Without positions a report at the wrong place of
  the right kind still counts: treat these numbers as an upper bound.
- `positions` (every change has positions in the first before scan's coordinates, e.g. clicked in
  the viewer): a report matches a change of the same kind within --margin of its point or box,
  at both ends for a move, as in `benchmarks/alignment.py`. Robin's reports at a rotated object
  are counted as `near_rotation`, not as false alarms.
In both modes each change matches at most one report; extra reports and wrong kinds are false
alarms. A move reported as missing + new is a missed move plus two false alarms (the same rule
as the synthetic benchmark); in `positions` mode it is also listed under `split_moves`.
"""

import argparse
import json
import platform
import re
import sys
import time
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "data/real-pairs-benchmark"
DETECTORS = ("changes", "twin")
KINDS = ("moved", "rotated", "missing", "new")

TWIN_KIND = {"moved": "moved", "rotated": "rotated", "added": "new", "removed": "missing", "modified": "modified"}
TWIN_ABSTAIN = ("possibly_occluded", "not_observed", "uncertain")

# The twin's words (twin/perception.py LABELS values). Kept here so scoring and its tests do not
# load the detector; test_real_pairs.py checks the two agree.
TWIN_LABELS = frozenset({
    "chair", "sofa", "bed", "table", "monitor", "laptop", "plant", "bag", "suitcase", "bottle", "cup", "book",
    "vase", "clock", "bench", "keyboard", "mouse", "microwave", "oven", "sink", "refrigerator", "toilet",
    "umbrella", "toy", "ball", "bowl", "phone", "remote", "toaster",
})
LABEL_ALIASES = {
    "backpack": "bag", "rucksack": "bag", "handbag": "bag", "desk": "table", "dining table": "table",
    "couch": "sofa", "tv": "monitor", "screen": "monitor", "potted plant": "plant", "fridge": "refrigerator",
    "stool": "chair", "office chair": "chair", "armchair": "chair", "books": "book", "shelf of books": "book",
}
UNLABELLED = "object"


def normalise_label(label: str | None) -> str | None:
    """A noted label in the twin's words where it has one ("Backpack" → "bag", "chairs" → "chair")."""
    if not label:
        return None
    text = re.sub(r"\s+", " ", label.strip().lower())
    for candidate in (text, text[:-1] if text.endswith("s") else None, text[:-2] if text.endswith("es") else None):
        if candidate in TWIN_LABELS:
            return candidate
        if candidate in LABEL_ALIASES:
            return LABEL_ALIASES[candidate]
    return text


def labels_agree(truth_label: str | None, reported: str | None) -> bool:
    """The twin's label fits the noted one; its unlabelled "object" fits anything (a bin, a box)."""
    if truth_label is None or reported is None or reported == UNLABELLED:
        return True
    return normalise_label(truth_label) == normalise_label(reported)


# --- truth -----------------------------------------------------------------------------------


class TruthError(ValueError):
    pass


def _vec(value, where: str, name: str):
    if value is None:
        return None
    if not (isinstance(value, list) and len(value) == 3 and all(isinstance(v, (int, float)) for v in value)):
        raise TruthError(f"{where}: {name} must be [x, y, z]")
    return [float(v) for v in value]


def load_room(data: dict, source: str = "truth") -> dict:
    """Validate one room's truth and fill defaults. Raises TruthError naming the problem."""
    if not isinstance(data, dict) or not data.get("room"):
        raise TruthError(f"{source}: needs \"room\"")
    scans = data.get("scans") or {}
    befores = [s for s in scans.get("before") or [] if s]
    afters = [s for s in scans.get("after") or [] if s]
    if not befores:
        raise TruthError(f"{source}: needs at least one scan id in scans.before")
    changes = []
    for k, change in enumerate(data.get("changes") or []):
        where = f"{source}: changes[{k}]"
        kind = change.get("kind")
        if kind not in KINDS:
            raise TruthError(f"{where}: kind must be one of {', '.join(KINDS)}, not {kind!r}")
        clean = {"kind": kind, "label": change.get("label") or None, "note": change.get("note")}
        for key in ("distance_m", "degrees"):
            if change.get(key) is not None:
                if not isinstance(change[key], (int, float)) or change[key] < 0:
                    raise TruthError(f"{where}: {key} must be a non-negative number")
                clean[key] = float(change[key])
        clean["position"] = _vec(change.get("position"), where, "position")
        clean["previous_position"] = _vec(change.get("previous_position"), where, "previous_position")
        clean["size"] = _vec(change.get("size"), where, "size")
        if kind != "moved" and clean["previous_position"] is not None:
            raise TruthError(f"{where}: only a move has previous_position")
        changes.append(clean)
    to_metres = data.get("to_metres")
    if to_metres is not None and (not isinstance(to_metres, (int, float)) or to_metres <= 0):
        raise TruthError(f"{source}: to_metres must be a positive number")
    objects = data.get("objects") or {}
    if not all(isinstance(n, int) and n >= 0 for n in objects.values()):
        raise TruthError(f"{source}: objects must map a label to a count")
    return {"room": str(data["room"]), "before": befores, "after": afters, "changes": changes,
            "objects": objects, "to_metres": to_metres, "notes": data.get("notes")}


def positional(change: dict) -> bool:
    if change["position"] is None:
        return False
    return change["kind"] != "moved" or change["previous_position"] is not None


def room_pairs(room: dict) -> list[dict]:
    """before 1 → before 2 (unchanged), and every before → every after (the noted changes).

    Positions are in the first before scan's coordinates, so only its pairs score by position."""
    pairs = []
    name = room["room"]
    if len(room["before"]) > 1:
        pairs.append({"before": room["before"][0], "after": room["before"][1], "before_name": "before 1",
                      "after_name": "before 2", "unchanged": True, "changes": []})
    for i, before in enumerate(room["before"]):
        for j, after in enumerate(room["after"]):
            pairs.append({"before": before, "after": after, "before_name": f"before {i + 1}",
                          "after_name": f"after {j + 1}" if len(room["after"]) > 1 else "after",
                          "unchanged": False, "changes": room["changes"]})
    for pair in pairs:
        pair["room"] = name
        pair["id"] = f"{name} · {pair['before_name']} → {pair['after_name']}"
        pair["anchored"] = (pair["before"] == room["before"][0] and bool(pair["changes"])
                            and all(positional(c) for c in pair["changes"]))
    return pairs


def load_truth_dir(path: Path) -> list[dict]:
    """Every *.json in a directory except example*.json (the template), or the one file given."""
    files = sorted(f for f in path.glob("*.json") if not f.name.startswith("example")) if path.is_dir() else [path]
    if not files:
        raise TruthError(f"No truth files (*.json) in {path}")
    return [load_room(json.loads(f.read_text()), f.name) for f in files]


# --- detector output, in one shape ----------------------------------------------------------


def changes_predictions(changes) -> list[dict]:
    """Robin's `models.Change` list (or its dicts) → reports. Positions in before-scan units."""
    result = []
    for change in changes:
        c = change if isinstance(change, dict) else change.model_dump()
        p = {"kind": c["kind"], "label": None, "position": list(c["position"]),
             "previous_position": list(c["previous_position"]) if c.get("previous_position") is not None else None}
        if p["previous_position"] is not None:
            p["distance"] = float(np.linalg.norm(np.subtract(p["position"], p["previous_position"])))
        result.append(p)
    return result


def twin_predictions(changes) -> tuple[list[dict], dict]:
    """The twin's `ObjectChange` list (or its dicts) → reports, plus counts of abstentions and of
    objects it found unchanged."""
    reports, other = [], {status: 0 for status in (*TWIN_ABSTAIN, "unchanged")}
    for change in changes:
        c = change if isinstance(change, dict) else change.model_dump(mode="json")
        status = str(c["status"])
        if status in other:
            other[status] += 1
            continue
        kind = TWIN_KIND[status]
        here = c.get("after_centre") if kind in ("moved", "new") else c.get("before_centre")
        p = {"kind": kind, "status": status, "label": c.get("label"), "confidence": c.get("confidence"),
             "position": list(here) if here is not None else None,
             "previous_position": list(c["before_centre"]) if kind == "moved" and c.get("before_centre") else None}
        if c.get("distance") is not None:
            p["distance"] = float(c["distance"])
        if c.get("distance_m") is not None:
            p["distance_m"] = float(c["distance_m"])
        if kind == "rotated" and c.get("rotation_degrees") is not None:
            p["degrees"] = abs(float(c["rotation_degrees"]))
        reports.append(p)
    return reports, other


# --- scoring ----------------------------------------------------------------------------------

INFEASIBLE = 1e9


def _box_distance(point, centre, size) -> float:
    delta = np.abs(np.subtract(point, centre))
    if size is not None:
        delta = delta - np.asarray(size) / 2
    return float(np.linalg.norm(np.maximum(delta, 0)))


def _ends(change: dict) -> list[tuple[str, str]]:
    return [("position", "position"), ("previous_position", "previous_position")] if change["kind"] == "moved" else [("position", "position")]


def score_pair(truth: list[dict], reports: list[dict], *, mode: str, rotations: bool, labels: bool,
               to_metres: float | None, margin_m: float = 0.3, distance_tolerance: tuple[float, float] = (0.4, 0.3),
               angle_tolerance: float = 30.0) -> dict:
    """Match noted changes to reports, one to one. See the module docstring for the rules.

    mode: "counts" or "positions". rotations/labels: whether the detector reports them.
    to_metres: one before-scan unit in metres (None: unknown, distances and margins cannot be checked).
    distance_tolerance: (absolute m, share of the noted distance), the larger applies."""
    notes = []
    if mode == "positions" and to_metres is None:
        notes.append("no metric scale: positions cannot be checked, scored by counts")
        mode = "counts"
    margin = margin_m / to_metres if to_metres else None
    scorable = [k for k, t in enumerate(truth) if rotations or t["kind"] != "rotated"]
    unscorable = [k for k in range(len(truth)) if k not in scorable]
    if unscorable:
        notes.append(f"{len(unscorable)} rotation(s) not scorable: this detector has no rotation output")

    for r in reports:
        if "distance_m" not in r and r.get("distance") is not None and to_metres:
            r["distance_m"] = r["distance"] * to_metres
    unchecked = set()
    cost = np.full((len(scorable), len(reports)), INFEASIBLE)
    for row, k in enumerate(scorable):
        t = truth[k]
        for col, r in enumerate(reports):
            if r["kind"] != t["kind"]:
                continue
            if mode == "positions":
                if r.get("position") is None or (t["kind"] == "moved" and r.get("previous_position") is None):
                    continue
                distances = [_box_distance(r[re], t[te], t["size"]) for te, re in _ends(t)]
                if max(distances) <= margin:
                    cost[row, col] = sum(distances)
                continue
            if labels and not labels_agree(t["label"], r.get("label")):
                continue
            c = 0.05 if labels and r.get("label") == UNLABELLED else 0.0
            if t["kind"] == "moved" and t.get("distance_m") is not None:
                if r.get("distance_m") is None:
                    unchecked.add("distance")
                else:
                    tolerance = max(distance_tolerance[0], distance_tolerance[1] * t["distance_m"])
                    error = abs(r["distance_m"] - t["distance_m"])
                    if error > tolerance:
                        continue
                    c += error / tolerance
            if t["kind"] == "rotated" and t.get("degrees") is not None:
                if r.get("degrees") is None:
                    unchecked.add("angle")
                else:
                    error = abs(r["degrees"] - t["degrees"])
                    if error > angle_tolerance:
                        continue
                    c += error / angle_tolerance
            cost[row, col] = c
    for what in sorted(unchecked):
        notes.append(f"{what} not checked for some reports (no metric scale or not reported)")

    matched = {}
    if cost.size:
        rows, cols = linear_sum_assignment(cost)
        matched = {scorable[r]: int(c) for r, c in zip(rows, cols) if cost[r, c] < INFEASIBLE}
    by_report = {c: k for k, c in matched.items()}

    near_rotation, false_alarms = [], []
    for col, r in enumerate(reports):
        if col in by_report:
            continue
        if mode == "positions" and unscorable and r.get("position") is not None and any(
                min(_box_distance(r[end], truth[k]["position"], truth[k]["size"])
                    for end in ("position", "previous_position") if r.get(end) is not None) <= margin
                for k in unscorable):
            near_rotation.append(col)
        else:
            false_alarms.append(col)

    missed = [k for k in scorable if k not in matched]
    split_moves = []
    if mode == "positions":
        free = [(col, reports[col]) for col in false_alarms]
        for k in missed:
            t = truth[k]
            if t["kind"] != "moved":
                continue
            old = [c for c, r in free if r["kind"] == "missing" and _box_distance(r["position"], t["previous_position"], t["size"]) <= margin]
            new = [c for c, r in free if r["kind"] == "new" and _box_distance(r["position"], t["position"], t["size"]) <= margin]
            if old and new:
                split_moves.append({"change": k, "reports": [old[0], new[0]]})

    per_kind = {}
    for kind in (*KINDS, "modified"):
        noted = sum(t["kind"] == kind for t in truth)
        reported = sum(r["kind"] == kind for r in reports)
        if noted or reported:
            per_kind[kind] = {"truth": noted, "reported": reported, "hits": sum(truth[k]["kind"] == kind for k in matched)}
    result = {
        "mode": mode, "truth": len(scorable), "hits": len(matched), "missed": len(missed),
        "false_alarms": len(false_alarms), "near_rotation": len(near_rotation), "not_scorable": len(unscorable),
        "per_kind": per_kind, "matches": [{"change": k, "report": c} for k, c in sorted(matched.items())],
        "missed_changes": missed, "false_alarm_reports": false_alarms, "notes": notes,
    }
    if mode == "positions":
        result["split_moves"] = split_moves
        if labels:
            result["labels_agree"] = sum(labels_agree(truth[k]["label"], reports[c].get("label")) for k, c in matched.items())
    elif unscorable and false_alarms:
        notes.append("false alarms may include reports at the turned object(s); add positions to separate them")
    return result


def inventory(objects: dict, found_labels: list[str]) -> dict:
    """Noted object counts against the twin's objects in the before scan, label by label."""
    found = {}
    for label in found_labels:
        found[label] = found.get(label, 0) + 1
    rows = {}
    for label, count in objects.items():
        word = normalise_label(label)
        rows[label] = {"twin_label": word if word in TWIN_LABELS else None, "noted": count,
                       "found": found.get(word, 0) if word in TWIN_LABELS else None}
    return {"labels": rows, "unlabelled_objects": found.get(UNLABELLED, 0), "objects_found": len(found_labels)}


def summarise(pairs: list[dict], detector: str) -> dict:
    s = {"pairs": 0, "errors": 0, "truth": 0, "hits": 0, "missed": 0, "false_alarms_changed": 0,
         "unchanged_pairs": 0, "false_alarms_unchanged": 0, "not_scorable": 0, "near_rotation": 0, "abstained": 0,
         "seconds": 0.0}
    for pair in pairs:
        run = pair["detectors"].get(detector)
        if run is None:
            continue
        s["pairs"] += 1
        s["errors"] += "error" in run
        s["seconds"] += run.get("seconds", 0.0)
        score = run["score"]
        s["abstained"] += sum(run.get("abstained", {}).values())
        if pair["unchanged"]:
            s["unchanged_pairs"] += 1
            s["false_alarms_unchanged"] += score["false_alarms"]
        else:
            for key in ("truth", "hits", "missed", "not_scorable", "near_rotation"):
                s[key] += score[key]
            s["false_alarms_changed"] += score["false_alarms"]
    s["seconds"] = round(s["seconds"], 1)
    return s


# --- running the detectors ------------------------------------------------------------------


def run_changes(before_root: Path, after_root: Path) -> dict:
    from changes import compare
    from changes.alignment import AlignmentError
    from models import RoomModel

    before = RoomModel.model_validate_json((before_root / "room_model.json").read_text())
    after = RoomModel.model_validate_json((after_root / "room_model.json").read_text())
    try:
        changes = compare(before, after)
    except AlignmentError as error:
        return {"error": f"alignment_failed: {error}", "raw": []}
    raw = [c.model_dump() for c in changes]
    return {"raw": raw, "reports": changes_predictions(raw)}


def run_twin(before_root: Path, after_root: Path, comparison_id: str) -> dict:
    from twin.compare import compare_scans
    from twin.errors import TwinError
    from twin.pipeline import load_scene

    try:
        comparison = compare_scans(before_root, after_root, comparison_id, before_id=before_root.name, after_id=after_root.name)
    except TwinError as error:
        return {"error": f"{error.code}: {error.message}", "raw": []}
    raw = [c.model_dump(mode="json") for c in comparison.changes]
    reports, other = twin_predictions(raw)
    scene = load_scene(before_root)
    result = {"raw": raw, "reports": reports, "abstained": {k: other[k] for k in TWIN_ABSTAIN},
              "unchanged_objects": other["unchanged"],
              "registration": comparison.registration.model_dump(mode="json") if comparison.registration else None,
              "units": comparison.units.model_dump() if comparison.units else None,
              "before_labels": [o.label for o in scene.objects] if scene else []}
    if comparison.registration and comparison.registration.status == "failed":
        result["error"] = "registration_failed: every object is uncertain"
    return result


def scan_scale(root: Path, override: float | None) -> tuple[float | None, str]:
    """Metres per model unit of a scan, and where that number comes from."""
    if override:
        return float(override), "truth file"
    if (root / "model_info.json").is_file():
        return 1.0, "AR scan (metres)"
    scene = root / "twin/v1/scene.json"
    if scene.is_file():
        units = json.loads(scene.read_text()).get("units") or {}
        if units.get("kind") in ("metres", "estimated-metres"):
            return float(units["to_metres"]), f"twin estimate ({units['kind']}, ±{100 * units.get('uncertainty', 0):.0f}%)"
    return None, "unknown (run the twin once, or set to_metres in the truth)"


# --- report ---------------------------------------------------------------------------------


def _kinds_cell(score: dict) -> str:
    short = {"moved": "mov", "rotated": "rot", "missing": "miss", "new": "new", "modified": "mod"}
    return " ".join(f"{short[k]} {v['hits']}/{v['truth']}" + (f"+{v['reported'] - v['hits']}" if v["reported"] > v["hits"] else "")
                    for k, v in score["per_kind"].items())


def print_table(report: dict) -> None:
    width = max([4, *(len(p["id"]) for p in report["pairs"])])
    header = f"{'pair':{width}} {'detector':8} {'mode':9} {'hits':>7} {'false':>5} {'abst':>4}  per kind (hits/truth+extra)"
    print(header)
    print("-" * len(header))
    for pair in report["pairs"]:
        for name, run in pair["detectors"].items():
            s = run["score"]
            hits = "-" if pair["unchanged"] else f"{s['hits']}/{s['truth']}"
            abst = sum(run.get("abstained", {}).values()) if "abstained" in run else "-"
            extra = []
            if "error" in run:
                extra.append(run["error"].split(":")[0])
            if s["not_scorable"]:
                extra.append(f"{s['not_scorable']} rot. n/a")
            if s.get("near_rotation"):
                extra.append(f"{s['near_rotation']} near rot.")
            mode = "unchanged" if pair["unchanged"] else s["mode"]
            print(f"{pair['id']:{width}} {name:8} {mode:9} {hits:>7} {s['false_alarms']:>5} {abst!s:>4}  "
                  f"{_kinds_cell(s)}{'  [' + ', '.join(extra) + ']' if extra else ''}")
    print()
    for name, s in report["summary"].items():
        rotations = f", {s['not_scorable']} rotations not scorable" if s["not_scorable"] else ""
        print(f"{name:8} changed pairs: {s['hits']}/{s['truth']} hits, {s['false_alarms_changed']} false alarms{rotations}; "
              f"unchanged pairs: {s['false_alarms_unchanged']} false alarms in {s['unchanged_pairs']}; "
              f"{s['abstained']} abstained; {s['errors']} errors; {s['seconds']} s")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, allow_nan=False))
    tmp.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--truth", type=Path, required=True, help="directory of room truth files (*.json), or one file")
    parser.add_argument("--scans-dir", type=Path, required=True, help="directory holding the processed scans, one per id")
    parser.add_argument("--detectors", nargs="+", choices=DETECTORS, default=list(DETECTORS))
    parser.add_argument("--rooms", nargs="+", help="only these rooms (as named in the truth)")
    parser.add_argument("--margin", type=float, default=0.3, help="positions mode: metres from a marked point or box")
    parser.add_argument("--distance-tolerance", type=float, nargs=2, default=[0.4, 0.3], metavar=("METRES", "SHARE"),
                        help="counts mode: a move's distance may be off by the larger of these (default 0.4 m, 30%%)")
    parser.add_argument("--angle-tolerance", type=float, default=30.0, help="counts mode: degrees")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    try:
        rooms = load_truth_dir(args.truth)
    except (TruthError, json.JSONDecodeError) as error:
        parser.error(str(error))
    if args.rooms:
        rooms = [r for r in rooms if r["room"] in args.rooms]
    pairs = [p for room in rooms for p in room_pairs(room)]
    by_room = {r["room"]: r for r in rooms}
    missing = sorted({s for p in pairs for s in (p["before"], p["after"]) if not (args.scans_dir / s).is_dir()})
    if missing:
        parser.error(f"Not in {args.scans_dir}: {', '.join(missing)}")

    report = {"truth": rooms, "settings": {"detectors": args.detectors, "margin_m": args.margin,
                                           "distance_tolerance": args.distance_tolerance, "angle_tolerance": args.angle_tolerance},
              "environment": {"python": sys.version.split()[0], "machine": platform.machine()}, "pairs": []}
    for pair in pairs:
        room = by_room[pair["room"]]
        before_root, after_root = args.scans_dir / pair["before"], args.scans_dir / pair["after"]
        entry = {k: pair[k] for k in ("id", "room", "before", "after", "before_name", "after_name", "unchanged", "anchored")}
        entry["detectors"] = {}
        runs = {}
        for name in args.detectors:  # run first: the twin's scene gives classic scans a scale
            start = time.perf_counter()
            slug = re.sub(r"[^a-z0-9]+", "-", pair["id"].lower()).strip("-")
            runs[name] = run_changes(before_root, after_root) if name == "changes" else run_twin(before_root, after_root, slug)
            runs[name]["seconds"] = round(time.perf_counter() - start, 2)
        to_metres, source = scan_scale(before_root, room["to_metres"])
        entry["scale"] = {"to_metres": to_metres, "source": source}
        for name, run in runs.items():
            run["score"] = score_pair(pair["changes"], run.get("reports", []), mode="positions" if pair["anchored"] else "counts",
                                      rotations=name == "twin", labels=name == "twin", to_metres=to_metres, margin_m=args.margin,
                                      distance_tolerance=tuple(args.distance_tolerance), angle_tolerance=args.angle_tolerance)
            if name == "twin" and room["objects"] and pair["before_name"] == "before 1":
                run["inventory"] = inventory(room["objects"], run.get("before_labels", []))
            entry["detectors"][name] = run
        report["pairs"].append(entry)
        report["summary"] = {name: summarise(report["pairs"], name) for name in args.detectors}
        write_json(args.out / "results.json", report)
    report["summary"] = {name: summarise(report["pairs"], name) for name in args.detectors}
    write_json(args.out / "results.json", report)
    print_table(report)
    print(f"\nResults {args.out / 'results.json'}")


if __name__ == "__main__":
    main()
