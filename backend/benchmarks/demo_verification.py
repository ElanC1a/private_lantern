"""Per-end camera and floor verification of the shipped example comparisons only.

The 9 Dec experiment (README, "Verification and move-pairing experiments") verified every end of
every change on its own evidence (`endpoints-relaxed` in endpoint_verification.py: a 10% patch,
4° and 2 depth pixels): on the synthetic walks it removed every false alarm and every wrong move
link and kept the most true ends, but on real pairs it added false alarms. So it is not in the
API: real scans are compared as before. It runs here, when the example comparisons are written
(demo_comparisons.py), on the synthetic rooms whose camera walk is known (demo_geometry.DEMO_WALKS)
and fixes their metres. On the examples filmed on that walk (10 Dec) it keeps all 14 true ends
and leaves 1 of 13 false ones; `endpoints` (a 15% patch) also dropped two chair ends.

An end is kept when the verifier confirms it ("confirmed"). A move keeps both ends, or becomes the
end that was confirmed (`missing` at its old place, `new` at its new one); a change with no
confirmed end is left out.
"""

from pathlib import Path

from benchmarks.alignment import matrix, project
from benchmarks.camera_visibility import room_cameras
from benchmarks.endpoint_verification import VARIANTS, make_context, verify_cluster
from demo_geometry import demo_walk_poses, fit_camera_path
from models import Change

VARIANT = VARIANTS["endpoints-relaxed"]


def _ends(index, change, trace, found):
    """(kind, points in before coordinates) of each end of change `index`, old end first."""
    i, j = trace.sources[index]
    ends = []
    if i is not None:
        ends.append(("missing", found.missing[i]))
    elif index in trace.faded:  # a move from a faded place: its old end has no missing cluster
        ends.append(("missing", found.faded[trace.faded[index]]))
    if j is not None:
        ends.append(("new", found.new[j]))
    return ends


def verified(room: str, scans: dict[str, Path], points: dict[str, list], transform,
             changes: list[Change], trace, found) -> list[Change]:
    """`changes` (compare's, with its `trace` and clusters `found`) as the verifier leaves them.
    `scans`: the before and after scan directories (cameras.json); `points`: their models' points;
    `transform`: after_to_before."""
    centres, _ = demo_walk_poses(room)
    before_world = matrix(*fit_camera_path(scans["before"], centres))
    transforms = {"before": before_world,
                  "after": before_world @ matrix(transform.scale, transform.rotation, transform.translation)}
    inputs = {side: (scans[side], points[side]) for side in ("before", "after")}
    context = make_context(inputs, transforms, lambda side: room_cameras(scans[side], transforms[side]))
    out = []
    for index, change in enumerate(changes):
        kept = {kind for kind, cluster in _ends(index, change, trace, found)
                if verify_cluster(project(cluster, before_world), kind, context, VARIANT)["status"] == "confirmed"}
        if change.kind != "moved":
            if change.kind in kept:
                out.append(change)
        elif kept == {"missing", "new"}:
            out.append(change)
        elif kept == {"missing"}:
            out.append(change.model_copy(update={"kind": "missing", "position": change.previous_position, "previous_position": None}))
        elif kept == {"new"}:
            out.append(change.model_copy(update={"previous_position": None, "kind": "new"}))
    return out

