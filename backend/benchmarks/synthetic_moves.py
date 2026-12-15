"""Known changes injected into real AR models: test pairs for the change detector with ground truth.

Real phone scans of real changes are few and their truth is approximate. Here the scene, and its
noise, is real (AR models: metres, +y up), and the change is injected, so its truth is exact:

Pair types
  same   before = the model; after = an independent copy of it (`same_scan`): 85% of the points,
         1 cm Gaussian noise each, and a smooth random warp of about 4 cm, so the two disagree in
         patches as two real reconstructions do. No real change in between.
  pair   a real before/after pair (two scans); the change goes into both so that it happens
         between them. Truth is in the before scan's frame; `reference` is the after-to-before
         transform used to place things in the after scan (the detector's own alignment of the
         untouched pair, or a given one where the detector cannot align, e.g. stuz2).

Changes (in the before frame; the object stands on the floor, the 2nd percentile of heights)
  moved    at A in before, at B in after (distance d, any direction, random yaw); a `ghost` share
           of its after points stays at A (fusion rarely removes all of an object)
  missing  at A in before only
  new      at B in after only

Objects
  box      a crate (0.4 m), chair-sized (0.5 x 0.9 x 0.5 m) or cabinet (0.6 x 1.1 x 0.5 m) box:
           its top and four sides sampled at the scene's own point spacing, each scan independently
  segment  a real object of the before model: a compact cluster of points above the floor. Its
           copy in each scan is the before points (re-noised); "removing" it from a scan drops the
           scan's points within 10 cm of it

Realism knobs (per injected object, per scan)
  sigma     Gaussian noise on every point (2, 5, 10, 25 cm: core and the gap tiers)
  density   share of the sampled points kept
  visible   "all", or "one_side": only the faces turned towards a random horizontal direction
  thick     surface thickening: extra uniform offset of up to ±thick/2 along the face normal
  tag       give the scene and the object point_errors/point_tiers (tier from sigma: <= 5 cm core,
            <= 10 cm gap fill, else last resort) to exercise changes.options

B is a free spot: inside the scene's floor plan (convex hull of the points), within SEEN_WITHIN of
points of each scan (where both looked), at most FREE_POINTS
scene points in the object's footprint between 20 cm above the floor and its top, at the requested
distance from A (A is chosen the same way, at random). A case without such a spot is skipped.

The detector runs as api/worker.py runs it: align, then compare (in metres), for several k
(changes.candidates.ERROR_SIGMAS; alignment does not depend on k, so it runs once). With --switches:
at k = 3, the default options ("all") and each remaining CompareOptions switch off (settings_for).
The off sides of the switches removed on 9 Dec 2026 (point errors, metric alignment and cells,
partial moves, uncertain gap fill, size names) are gone; their results are in README.md.
Scoring: benchmarks.real_pairs.score_pair in positions mode (a report matches within --margin of
the object's box, both ends for a move).

From backend/ (needs the scans; see README.md):

    .venv/bin/python -m benchmarks.synthetic_moves --scans-dir data/scans --out data/synthetic-moves
"""

import argparse
import itertools
import json
import os
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np
from scipy.spatial import Delaunay, cKDTree

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "data/synthetic-moves"

SIZES = {"crate": (0.4, 0.4, 0.4), "chair": (0.5, 0.9, 0.5), "cabinet": (0.6, 1.1, 0.5)}
"""Width (x), height (y), depth (z) in metres."""

SMALL_ROOMS = {"desk", "aa159e03"}
"""Bedrooms of about 4 x 4 m: no free spot a chair could move 1.5 m to, so their base object is a crate."""

SCENES = {
    # name: (before scan, after scan or None, after-to-before [yaw degrees, x, y, z] or None)
    "desk": ("3d2ce85f38214f01af45ddadb737f5b5", "7bb6a29273524307adc5eef425062fd3", None),
    "stuz2": ("fd9aba4760b745549f533a7e1f22cf55", "f7bd1155998041c2815cd404ad32a860", [51.0, -9.33, -0.02, 2.38]),
    "hge5": ("hge5", None, None),
    "aa159e03": ("aa159e038a214b18ad8d7ca0cbda34f3", None, None),
    "ba9b73b8": ("ba9b73b815ae447584a949afc41a3234", None, None),
    # An AR scan of a seminar/office room (dark floor, rows of white tables, a radiator, rolled
    # posters), 8 Dec 2026, 50k points; not the desk's room. Its directory under --scans-dir is
    # named after the date (the export had no scan id).
    "office": ("ar-2026-12-08", None, None),
}
"""stuz2's transform: brute-force yaw and FFT shift of the wall occupancy (the detector's own
alignment fails on this pair); window walls, alcove and corner coincide."""


@dataclass(frozen=True)
class Knobs:
    sigma: float = 0.02
    density: float = 1.0
    visible: str = "all"
    thick: float = 0.0
    ghost: float = 0.0
    tag: bool = False


@dataclass(frozen=True)
class Case:
    scene: str
    pair: str  # same | pair | pair_forced
    kind: str  # moved | missing | new | none
    source: str = "box"  # box | segment
    size: str = "chair"
    distance: float = 1.5
    knobs: Knobs = field(default_factory=Knobs)
    seed: int = 0
    sweep: str = ""


# --- scene ------------------------------------------------------------------------------------


@dataclass
class Scene:
    points: np.ndarray
    floor: float
    spacing: float
    hull: Delaunay
    tree: cKDTree
    seen: list = field(default_factory=list)
    """Floor-plan trees of every scan of the pair: a spot must be near points of each."""


def scene(points: np.ndarray) -> Scene:
    points = np.asarray(points, float)
    floor = float(np.quantile(points[:, 1], 0.02))
    tree = cKDTree(points)
    sample = points[np.random.default_rng(0).choice(len(points), min(5000, len(points)), replace=False)]
    spacing = float(np.median(tree.query(sample, k=[5])[0][:, 0]))
    return Scene(points, floor, spacing, Delaunay(points[:, [0, 2]]), tree, [cKDTree(points[::5, [0, 2]])])


def load_points(scan_dir: Path) -> np.ndarray:
    return np.asarray(json.loads((Path(scan_dir) / "room_model.json").read_text())["points"], float)


FREE_POINTS = 10
"""A spot is free when at most this many scene points stand in the object's footprint between
20 cm above the floor and its top (small rooms have no spot with none: the floor's own noise,
cables, a chair leg)."""


SEEN_WITHIN = 0.5
"""A spot needs a point of each scan (at any height) within this many metres on the floor plan:
an object in the middle of an empty hall, where neither scan has a point (stuz2's black floor),
is far easier to find than one among what the scans saw, and one where only one scan looked is
not a change the other could show."""


def free_spot(sc: Scene, size, rng, near=None, distance=None, avoid=None, tries=300):
    """A floor position (x, z) for an object of `size`: inside the floor plan, (almost) nothing there
    between 20 cm above the floor and its top, at `distance` from `near` (if given); `avoid` =
    (x, z, r) keeps it off another object. None if there is none."""
    radius = 0.5 * np.hypot(size[0], size[2])
    low = sc.points[:, [0, 2]].min(axis=0)
    high = sc.points[:, [0, 2]].max(axis=0)
    band = sc.points[(sc.points[:, 1] > sc.floor + 0.2) & (sc.points[:, 1] < sc.floor + size[1] + 0.1)]
    band_tree = cKDTree(band[:, [0, 2]]) if len(band) else None
    for _ in range(tries):
        if near is None:
            spot = rng.uniform(low, high)
        else:
            angle = rng.uniform(0, 2 * np.pi)
            spot = np.asarray(near) + distance * np.array([np.cos(angle), np.sin(angle)])
        # The whole footprint, not only its centre, inside the plan.
        ring = spot + radius * np.c_[np.cos(np.arange(8) * np.pi / 4), np.sin(np.arange(8) * np.pi / 4)]
        if (sc.hull.find_simplex(np.vstack((spot, ring))) < 0).any():
            continue
        if any(tree.query(spot)[0] > SEEN_WITHIN for tree in sc.seen):
            continue
        if band_tree is not None and band_tree.query_ball_point(spot, radius, return_length=True) > FREE_POINTS:
            continue
        if avoid is not None and np.hypot(*(spot - avoid[:2])) < radius + avoid[2]:
            continue
        return spot
    return None


# --- objects ----------------------------------------------------------------------------------


def box_surface(size, spacing, rng) -> tuple[np.ndarray, np.ndarray]:
    """Points and normals on a box's top and four sides (no bottom: it stands on the floor), local
    frame: footprint centred on the origin, from y = 0 up, as a scan samples it (one point per
    spacing²)."""
    w, h, d = size
    faces = [  # origin corner, edge u, edge v, normal
        ((-w / 2, h, -d / 2), (w, 0, 0), (0, 0, d), (0, 1, 0)),
        ((-w / 2, 0, -d / 2), (w, 0, 0), (0, h, 0), (0, 0, -1)),
        ((-w / 2, 0, d / 2), (w, 0, 0), (0, h, 0), (0, 0, 1)),
        ((-w / 2, 0, -d / 2), (0, 0, d), (0, h, 0), (-1, 0, 0)),
        ((w / 2, 0, -d / 2), (0, 0, d), (0, h, 0), (1, 0, 0)),
    ]
    points, normals = [], []
    for corner, u, v, n in faces:
        u, v = np.asarray(u, float), np.asarray(v, float)
        count = max(int(round(np.linalg.norm(u) * np.linalg.norm(v) / spacing**2)), 4)
        ab = rng.random((count, 2))
        points.append(np.asarray(corner) + ab[:, :1] * u + ab[:, 1:] * v)
        normals.append(np.tile(n, (count, 1)).astype(float))
    return np.vstack(points), np.vstack(normals)


def segments(sc: Scene, cell: float = 0.1) -> list[np.ndarray]:
    """Index arrays of standing, compact objects in the scene: connected 10 cm cells of points from
    5 cm above the floor up to 2 m, starting within 30 cm of the floor, 0.25-1.5 m across, at least
    25 cm tall and 60 points, and not touching anything taller than 2 m (a wall)."""
    from scipy import ndimage

    above = np.flatnonzero((sc.points[:, 1] > sc.floor + 0.05) & (sc.points[:, 1] < sc.floor + 2.0))
    if len(above) < 60:
        return []
    cells = np.floor((sc.points[above] - sc.points[above].min(axis=0)) / cell).astype(int)
    grid = np.zeros(cells.max(axis=0) + 1, bool)
    grid[tuple(cells.T)] = True
    labels, count = ndimage.label(grid, structure=np.ones((3, 3, 3)))
    label = labels[tuple(cells.T)]
    tall = sc.points[:, 1] > sc.floor + 2.0
    tall_tree = cKDTree(sc.points[tall][:, [0, 2]]) if tall.any() else None
    result = []
    for k in range(1, count + 1):
        members = above[label == k]
        if len(members) < 60:
            continue
        p = sc.points[members]
        extent = np.ptp(p[:, [0, 2]], axis=0)
        if not (0.25 <= extent.max() <= 1.5) or np.ptp(p[:, 1]) < 0.25 or p[:, 1].min() > sc.floor + 0.3:
            continue
        if tall_tree is not None and tall_tree.query_ball_point(p[:, [0, 2]].mean(axis=0), extent.max() / 2 + 0.2, return_length=True) > 0:
            continue
        result.append(members)
    return result


def realise(points, normals, knobs: Knobs, rng, view=None):
    """One scan's view of an object: density, visible faces, thickening, noise."""
    keep = rng.random(len(points)) < knobs.density
    if knobs.visible == "one_side":
        direction = view if view is not None else rng.normal(size=2)
        direction = np.array([direction[0], 0, direction[1]]) / np.hypot(*direction)
        facing = normals @ direction
        # Up-facing tops are seen from any side; sides only from the phone's side.
        keep &= (facing > 0.1) | (normals[:, 1] > 0.9)
    points, normals = points[keep], normals[keep]
    if knobs.thick:
        points = points + normals * rng.uniform(-knobs.thick / 2, knobs.thick / 2, (len(points), 1))
    return points + rng.normal(0, knobs.sigma, points.shape)


def _yaw(degrees):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _local_normals(points: np.ndarray) -> np.ndarray:
    """Normals of a real segment, from its 12 nearest neighbours, turned away from its centre."""
    tree = cKDTree(points)
    neighbours = points[tree.query(points, k=min(12, len(points)))[1]]
    centred = neighbours - neighbours.mean(axis=1, keepdims=True)
    normals = np.linalg.eigh(np.einsum("nki,nkj->nij", centred, centred))[1][:, :, 0]
    outward = points - points.mean(axis=0)
    return normals * np.where(np.einsum("ij,ij->i", normals, outward) < 0, -1, 1)[:, None]


def tier_of(sigma: float) -> int:
    return 0 if sigma <= 0.05 else 1 if sigma <= 0.10 else 2


# --- pairs ------------------------------------------------------------------------------------


@dataclass
class Injected:
    before: np.ndarray
    after: np.ndarray  # in the after scan's own frame
    after_errors: np.ndarray | None
    after_tiers: np.ndarray | None
    truth: list[dict]
    image: dict  # what to draw: object points at A (before) and B (after), in the before frame


def _apply(transform, points):
    return points if transform is None else transform.apply(points)


def _inverse(transform, points):
    if transform is None:
        return points
    return ((points - transform.translation) @ transform.rotation) / transform.scale


def inject(case: Case, before: np.ndarray, after_in_before: np.ndarray, sc: Scene, rng) -> Injected | None:
    """The case's change, in the before frame. `after_in_before`: the after scan's points placed in
    the before frame (the caller turns them back). None when no free spot is found."""
    knobs = case.knobs
    after_tag = np.zeros(len(after_in_before), bool)  # which after points are injected
    if case.kind == "none":
        return Injected(before, after_in_before, None, None, [], {})
    if case.source == "box":
        size = SIZES[case.size]
        local, normals = box_surface(size, sc.spacing, rng)
        local_after, normals_after = box_surface(size, sc.spacing, rng)
    else:
        found = segments(sc)
        if not found:
            return None
        members = found[rng.integers(len(found))]
        p = sc.points[members]
        centre = np.r_[p[:, [0, 2]].mean(axis=0), sc.floor][[0, 2, 1]]
        local = p - centre
        normals = _local_normals(p)
        local_after, normals_after = local, normals
        extent = np.ptp(p, axis=0)
        size = (extent[0], extent[1] + (p[:, 1].min() - sc.floor), extent[2])
    footprint = 0.5 * np.hypot(size[0], size[2])
    for _ in range(30):  # an A from which B can be reached
        a = centre[[0, 2]] if case.source == "segment" else free_spot(sc, size, rng)
        if a is None:
            return None
        b = None
        if case.kind in ("moved", "new"):
            b = free_spot(sc, size, rng, near=a if case.kind == "moved" else None,
                          distance=case.distance if case.kind == "moved" else None,
                          # A moved object may overlap where it was (a nudge); a new one stands apart.
                          avoid=np.r_[a, footprint] if case.kind == "new" else None, tries=60)
        if b is not None or case.kind == "missing":
            break
    else:
        return None
    floor = sc.floor
    yaw_a, yaw_b = rng.uniform(0, 360), rng.uniform(0, 360)
    view = rng.normal(size=2)

    def at(spot, yaw, pts, nrm):
        rotation = _yaw(yaw)
        placed = realise(pts, nrm, knobs, rng, view)
        return placed @ rotation.T + np.array([spot[0], floor, spot[1]])

    image = {}
    truth_box = {"size": [float(size[0]), float(size[1]), float(size[2])], "label": case.size if case.source == "box" else "segment"}
    centre_a = [float(a[0]), floor + size[1] / 2, float(a[1])]
    after_points = after_in_before
    added = np.zeros((0, 3))
    if case.source == "box":
        if case.kind in ("moved", "missing"):
            object_before = at(a, yaw_a, local, normals)
            before = np.vstack((before, object_before))
            image["before"] = object_before
        if case.kind == "moved" and knobs.ghost > 0:
            ghost = at(a, yaw_a, local_after, normals_after)
            added = ghost[rng.random(len(ghost)) < knobs.ghost]
    else:
        # The object is real: it is at A in both scans already. Missing and moved take it out of
        # the after scan (leaving a ghost share); new and moved put a copy at B.
        if case.kind in ("moved", "missing"):
            near = cKDTree(p).query(after_points)[0] < 0.10
            stays = near & (rng.random(len(after_points)) < knobs.ghost)
            after_points = after_points[~near | stays]
            after_tag = after_tag[~near | stays]
        image["before"] = p
        yaw_a = 0.0
    if b is not None:
        moved = at(b, yaw_b, local_after, normals_after)
        added = np.vstack((added, moved))
        image["after"] = moved
    after_points = np.vstack((after_points, added))
    after_tag = np.r_[after_tag, np.ones(len(added), bool)]

    if case.kind == "moved":
        truth = [{"kind": "moved", "previous_position": centre_a, "position": [float(b[0]), floor + size[1] / 2, float(b[1])], **truth_box}]
    elif case.kind == "missing":
        truth = [{"kind": "missing", "position": centre_a, "previous_position": None, **truth_box}]
    else:
        truth = [{"kind": "new", "position": [float(b[0]), floor + size[1] / 2, float(b[1])], "previous_position": None, **truth_box}]
    errors = tiers = None
    if knobs.tag:
        errors = np.where(after_tag, knobs.sigma, 0.02)
        tiers = np.where(after_tag, tier_of(knobs.sigma), 0)
    return Injected(before, after_points, errors, tiers, truth, image | {"a": a, "b": b, "size": size})


def same_scan(points: np.ndarray, rng, sigma: float = 0.01, keep: float = 0.85, warp: float = 0.04,
              wavelength: float = 1.5) -> np.ndarray:
    """An independent copy of a scan: a random `keep` share of the points, each moved by Gaussian
    `sigma`, and the whole copy bent by a smooth random displacement field of about `warp` metres
    (RMS per axis) that changes over `wavelength`: two real reconstructions of one room do not
    disagree point by point but in patches (drift, depth bias), e.g. the desk pair's surfaces
    5-10 cm apart. warp 0.04 gives about the desk pair's measured pair noise (2.4 vs 2.6 cm)."""
    kept = points[rng.random(len(points)) < keep]
    field = np.zeros_like(kept)
    waves = 8
    for axis in range(3):
        directions = rng.normal(size=(waves, 3))
        directions /= np.linalg.norm(directions, axis=1, keepdims=True)
        frequencies = 2 * np.pi / (wavelength * rng.uniform(0.7, 1.4, waves))
        phases = rng.uniform(0, 2 * np.pi, waves)
        field[:, axis] = np.sin(kept @ directions.T * frequencies + phases).sum(axis=1) * warp * np.sqrt(2 / waves)
    return kept + field + rng.normal(0, sigma, kept.shape)


# --- detector ---------------------------------------------------------------------------------


def _model(points, errors=None, tiers=None):
    from models import RoomModel

    if errors is None and tiers is None:
        return RoomModel(points=points.tolist())

    class TieredModel(RoomModel):  # the fields AR models with gap fill carry (changes/options.py)
        point_errors: list[float] | None = None
        point_tiers: list[int] | None = None

    return TieredModel(points=points.tolist(), point_errors=errors.tolist(), point_tiers=tiers.tolist())


def settings_for(ks, switches: bool) -> dict:
    """{name: (CompareOptions, k)}. Without `switches`: the default options, per k. With
    `switches`: at k = 3, "all" (the defaults, every switch on) and "no <switch>" for each
    CompareOptions switch (only floor_plane is left)."""
    from dataclasses import fields

    from changes.options import CompareOptions

    if not switches:
        return {f"k={k:g}": (CompareOptions(), k) for k in ks}
    return {"all": (CompareOptions(), 3.0)} | {f"no {f.name}": (CompareOptions(**{f.name: False}), 3.0)
                                               for f in fields(CompareOptions)}


def detect(before, after, errors, tiers, forced, settings) -> dict:
    """{setting: reports or {"error": ...}}, as api/worker.py runs the comparison (AR: metric)."""
    import changes.candidates as candidates
    from benchmarks.real_pairs import changes_predictions
    from changes import compare
    from changes.alignment import AlignmentError, align

    b, a = _model(before), _model(after, errors, tiers)
    out = {}
    try:
        transform = forced or align(b, a, metric=True)  # AR scans, as api/worker.py; the options do not change it
    except AlignmentError as error:
        transform = error
    for name, (options, k) in settings.items():
        if isinstance(transform, AlignmentError):
            out[name] = {"error": str(transform)}
            continue
        saved = candidates.ERROR_SIGMAS
        candidates.ERROR_SIGMAS = k
        try:
            changes = compare(b, a, after_to_before=transform, options=options, metric=True)
        finally:
            candidates.ERROR_SIGMAS = saved
        reports = changes_predictions(changes)
        for report, change in zip(reports, changes):
            report["uncertain"] = change.uncertain
        out[name] = {"reports": reports}
    return out


def score(truth, reports, margin) -> dict:
    from benchmarks.real_pairs import score_pair

    result = score_pair(truth, reports, mode="positions", rotations=False, labels=False, to_metres=1.0, margin_m=margin)
    out = {"hits": result["hits"], "false_alarms": result["false_alarms"], "reports": len(reports),
           "split": len(result.get("split_moves", []))}
    if truth:
        t = truth[0]
        from benchmarks.real_pairs import _box_distance

        def near(kind, end):
            return any(r["kind"] == kind and _box_distance(r["position"], t[end], t["size"]) <= margin for r in reports)

        out["old_end"] = t["kind"] != "new" and (out["hits"] > 0 or near("missing", "previous_position" if t["kind"] == "moved" else "position"))
        out["new_end"] = t["kind"] != "missing" and (out["hits"] > 0 or near("new", "position"))
    return out


# --- cases ------------------------------------------------------------------------------------


def sweep_cases(scene_name: str, pair: str, seeds: int) -> list[Case]:
    """One factor at a time around a chair-sized box (a crate in small rooms) moved 1.5 m with 2 cm noise."""
    base = Case(scene_name, pair, "moved", size="crate" if scene_name in SMALL_ROOMS else "chair")
    cases = [replace(base, kind="none", sweep="no change")]
    for d in (0.2, 0.5, 1.0, 2.0, 3.0):
        cases.append(replace(base, distance=d, sweep=f"distance {d:g} m"))
    for kind in ("moved", "missing", "new"):
        for sigma in (0.02, 0.05, 0.10, 0.25):
            cases.append(replace(base, kind=kind, knobs=Knobs(sigma=sigma), sweep=f"noise {100 * sigma:g} cm"))
        for size in SIZES:
            cases.append(replace(base, kind=kind, size=size, sweep=f"size {size}"))
    for name, knobs in (("one side seen", Knobs(visible="one_side")), ("half density", Knobs(density=0.5)),
                        ("ghost 30%", Knobs(ghost=0.3)), ("thick 5 cm", Knobs(thick=0.05)),
                        ("tagged 10 cm (tier 1)", Knobs(sigma=0.10, tag=True)), ("tagged 2 cm (core)", Knobs(sigma=0.02, tag=True))):
        cases.append(replace(base, knobs=knobs, sweep=name))
    cases.append(replace(base, source="segment", sweep="real segment"))
    cases.append(replace(base, source="segment", knobs=Knobs(ghost=0.3), sweep="real segment, ghost 30%"))
    # Unique `seed`s: equal cases get different objects and spots.
    return [replace(c, seed=1000 * i + s) for i, c in enumerate(cases) for s in range(seeds)]


_SCENES: dict = {}


def _scene_data(scans_dir: Path, name: str, pair: str, rescan_seed: int):
    """(before points, after points in its own frame or None, reference transform or None)."""
    key = (name, pair)
    if key not in _SCENES:
        from changes.alignment import Alignment, align

        before_id, after_id, forced = SCENES[name]
        before = load_points(scans_dir / before_id)
        after = reference = None
        if pair != "same":
            after = load_points(scans_dir / after_id)
            if forced is not None:
                reference = Alignment(1.0, _yaw(forced[0]), np.asarray(forced[1:], float))
            else:
                reference = align(_model(before), _model(after))
        sc = scene(before)
        if after is not None:
            sc.seen.append(cKDTree(_apply(reference, after)[::5, [0, 2]]))
        _SCENES[key] = (before, after, reference, sc)
    return _SCENES[key]


def run_case(args) -> dict:
    case, scans_dir, settings, margin = args
    before, after, reference, sc = _scene_data(scans_dir, case.scene, case.pair, case.seed)
    rng = np.random.default_rng(case.seed)
    if case.pair == "same":
        after_points = same_scan(before, rng)
    else:
        after_points = _apply(reference, after)
    injected = inject(case, before, after_points, sc, rng)
    result = {"case": asdict(case)}
    if injected is None:
        return result | {"skipped": "no free spot or segment"}
    after_own = _inverse(reference, injected.after) if case.pair != "same" else injected.after
    forced = reference if case.pair == "pair_forced" else None
    started = time.perf_counter()
    runs = detect(injected.before, after_own, injected.after_errors, injected.after_tiers, forced, settings)
    result["seconds"] = round(time.perf_counter() - started, 2)
    result["truth"] = injected.truth
    result["runs"] = {k: v if "error" in v else {**v, "score": score(injected.truth, v["reports"], margin)} for k, v in runs.items()}
    return result


def summarise(results: list[dict], settings: list[str]) -> str:
    """Markdown tables: per scene and pair type, per sweep value: detection of the injected change
    (moved as moved; and either end reported) and false alarms, per setting."""
    lines = []
    groups = {}
    for r in results:
        c = r["case"]
        groups.setdefault((c["scene"], c["pair"]), []).append(r)
    for (name, pair), rows in groups.items():
        lines += [f"\n### {name} · {pair}\n", "| sweep | kind | n | " + " | ".join(settings) + " |",
                  "|---|---|---|" + "---|" * len(settings)]
        by = {}
        for r in rows:
            by.setdefault((r["case"]["sweep"], r["case"]["kind"]), []).append(r)
        for (sweep, kind), cases in by.items():
            done = [r for r in cases if "runs" in r]
            cells = []
            for s in settings:
                runs = [r["runs"][s] for r in done if s in r["runs"]]
                failed = sum("error" in x for x in runs)
                scored = [x["score"] for x in runs if "score" in x]
                if not scored:
                    cells.append("align failed" if failed else "-")
                    continue
                fa = np.mean([x["false_alarms"] for x in scored])
                if kind == "none":
                    cells.append(f"FA {fa:.1f}")
                else:
                    hit = sum(x["hits"] for x in scored)
                    ends = sum(x["old_end"] or x["new_end"] for x in scored)
                    cell = f"{hit}/{len(scored)}" + (f" (end {ends})" if kind == "moved" else "") + f", FA {fa:.1f}"
                    cells.append(cell + (f", {failed} align failed" if failed else ""))
            lines.append(f"| {sweep} | {kind} | {len(done)}/{len(cases)} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scans-dir", type=Path, required=True, help="directory with <scan id>/room_model.json")
    parser.add_argument("--scenes", nargs="+", default=list(SCENES), choices=list(SCENES))
    parser.add_argument("--pairs", nargs="+", default=["same", "pair", "pair_forced"], choices=["same", "pair", "pair_forced"],
                        help="pair types; pair/pair_forced only for scenes with an after scan (pair_forced: with a given transform)")
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--k", type=float, nargs="+", default=[3.0, 4.0, 5.0], help="ERROR_SIGMAS values")
    parser.add_argument("--switches", action="store_true",
                        help="compare the CompareOptions switches instead (k = 3): all on, each one off")
    parser.add_argument("--margin", type=float, default=0.3, help="metres from the truth box")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    cases = []
    for name, pair in itertools.product(args.scenes, args.pairs):
        before_id, after_id, forced = SCENES[name]
        if pair != "same" and after_id is None or pair == "pair_forced" and forced is None:
            continue
        if not (args.scans_dir / before_id / "room_model.json").is_file():
            print(f"skipping {name}: no {args.scans_dir / before_id / 'room_model.json'}")
            continue
        cases += sweep_cases(name, pair, args.seeds)
    settings = settings_for([float(f"{k:g}") for k in args.k], args.switches)
    work = [(c, args.scans_dir, settings, args.margin) for c in cases]
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    results = []
    started = time.monotonic()
    if args.workers > 1:
        import multiprocessing

        with multiprocessing.get_context("fork").Pool(args.workers) as pool:
            for i, r in enumerate(pool.imap(run_case, work, chunksize=1), 1):
                results.append(r)
                if i % 20 == 0:
                    print(f"{i}/{len(work)} cases, {time.monotonic() - started:.0f}s", flush=True)
    else:
        results = [run_case(w) for w in work]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(results, default=float))
    table = summarise(results, list(settings))
    (args.out / "summary.md").write_text(table + "\n")
    print(table)
    print(f"\n{len(results)} cases in {time.monotonic() - started:.0f}s; results {args.out / 'results.json'}")


if __name__ == "__main__":
    main()
