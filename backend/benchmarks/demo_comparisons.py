"""Check that the shipped demo comparisons are what the current code computes, or rewrite them.

The demo rooms ship their comparison results with the frontend: `frontend/public/demo/<room>/
comparison.json` (changes and after_to_before) and the change counts in `frontend/src/mocks/
demoRooms.json`. Nothing recomputes them when alignment or change detection changes, so they went
stale once: the unchanged student lounge showed 28 changes until they were re-run (!89,
changes/README.md finding 16). `benchmarks/test_demo_comparisons.py` runs the check
with the other tests.

From backend/:

    .venv/bin/python -m benchmarks.demo_comparisons          # check; exit status 1 if stale
    .venv/bin/python -m benchmarks.demo_comparisons --write  # re-run and rewrite the shipped files

The comparison runs as api/worker.py runs it with the default options (the demo models are
classic reconstructions, no model_info.json, so they are not a metric pair), then every end of
every change is verified with the cameras of the other scan (demo_verification.py). Only the
examples get that step: the walk of a synthetic room is known, a real scan's is not, and on real
pairs it did more harm than good.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
ROOMS = ("seminar-room", "lecture-hall", "student-lounge", "event-tent")
KINDS = ("moved", "missing", "new")
TOLERANCE = 1e-3
"""Positions and transforms may differ by this much (model units) between machines."""


def _paths(room: str) -> dict[str, Path]:
    base = FRONTEND / "public/demo" / room
    return {"comparison": base / "comparison.json", "before": base / "before/model.json", "after": base / "after/model.json",
            "before_scan": base / "before", "after_scan": base / "after"}


def recompute(room: str) -> tuple[list[dict], dict]:
    """(changes, after_to_before) of the room's shipped models: as the API would store them, then
    verified end by end (demo_verification.py)."""
    from benchmarks.demo_verification import verified
    from changes import describe
    from changes.alignment import align
    from changes.candidates import find_clusters
    from changes.matching import MatchTrace, match_moves
    from models import RoomModel

    paths = _paths(room)
    points = {side: json.loads(paths[side].read_text())["points"] for side in ("before", "after")}
    before, after = RoomModel(points=points["before"]), RoomModel(points=points["after"])
    transform = align(before, after)
    # changes.compare, step by step, to keep the clusters each change was made of.
    found = find_clusters(before, after, transform)
    trace = MatchTrace()
    changes = describe(match_moves(found.missing, found.new, trace=trace, faded=found.faded, metre=found.metre, cell=found.cell), trace, found)
    scans = {side: paths[f"{side}_scan"] for side in ("before", "after")}
    changes = verified(room, scans, points, transform, changes, trace, found)
    return ([change.model_dump(mode="json") for change in changes],
            {"scale": float(transform.scale), "rotation": transform.rotation.tolist(), "translation": transform.translation.tolist()})


def _close(first, second) -> bool:
    if first is None or second is None:
        return first is None and second is None
    return np.allclose(np.asarray(first, float), np.asarray(second, float), atol=TOLERANCE, rtol=0)


def _differences(room: str, shipped: dict, changes: list[dict], transform: dict, counts: dict) -> list[str]:
    out = []
    stored = shipped.get("after_to_before") or {}
    for key in ("scale", "rotation", "translation"):
        if not _close(stored.get(key), transform[key]):
            out.append(f"{room}: after_to_before.{key} is {stored.get(key)}, the code gives {transform[key]}")
    old = sorted(shipped["changes"], key=lambda c: (c["kind"], c["position"]))
    new = sorted(changes, key=lambda c: (c["kind"], c["position"]))
    old_counts = {kind: sum(c["kind"] == kind for c in old) for kind in KINDS}
    new_counts = {kind: sum(c["kind"] == kind for c in new) for kind in KINDS}
    if old_counts != new_counts:
        out.append(f"{room}: comparison.json has {old_counts} changes, the code finds {new_counts}")
    else:
        for a, b in zip(old, new):
            if not (_close(a["position"], b["position"]) and _close(a.get("previous_position"), b.get("previous_position"))):
                out.append(f"{room}: a {a['kind']} change is at {a['position']}, the code puts it at {b['position']}")
            for field in ("label", "uncertain"):
                if a.get(field) != b.get(field):
                    out.append(f"{room}: a {a['kind']} change at {a['position']} has {field} {a.get(field)!r}, the code gives {b.get(field)!r}")
    if counts.get("changes") != new_counts:
        out.append(f"{room}: demoRooms.json counts {counts.get('changes')}, the code finds {new_counts}")
    return out


def check(rooms=ROOMS) -> list[str]:
    """Every way the shipped files differ from what the current code computes ([] if none)."""
    summary = json.loads((FRONTEND / "src/mocks/demoRooms.json").read_text())
    out = []
    for room in rooms:
        changes, transform = recompute(room)
        shipped = json.loads(_paths(room)["comparison"].read_text())
        out += _differences(room, shipped, changes, transform, summary.get(room, {}))
    return out


def write(rooms=ROOMS) -> None:
    """Re-run the comparisons and rewrite comparison.json (changes, after_to_before) and the counts
    in demoRooms.json, as !89 did by hand (commit 56ccf26)."""
    summary_path = FRONTEND / "src/mocks/demoRooms.json"
    summary = json.loads(summary_path.read_text())
    for room in rooms:
        changes, transform = recompute(room)
        path = _paths(room)["comparison"]
        shipped = json.loads(path.read_text())
        shipped["changes"], shipped["after_to_before"] = changes, transform
        path.write_text(json.dumps(shipped, separators=(",", ":")))
        summary[room]["changes"] = {kind: sum(c["kind"] == kind for c in changes) for kind in KINDS}
        print(room, summary[room]["changes"])
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help="rewrite the shipped files from the current code")
    args = parser.parse_args()
    if args.write:
        write()
        return
    stale = check()
    print("\n".join(stale) if stale else "The shipped demo comparisons match the current code.")
    sys.exit(1 if stale else 0)


if __name__ == "__main__":
    main()
