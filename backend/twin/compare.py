"""Temporal change detection between two scans of a room, object by object.

    comparison = compare_scans(before_root, after_root, comparison_id)

1. Scenes for both scans (pipeline.py; cached).
2. Registration (registration.py). If it failed, every object is UNCERTAIN: no movement is claimed
   from a bad alignment.
3. Persistence: per object, the share of its points that the other scan still has within
   tolerance at the same place. An object whose geometry is still there did not leave, whatever
   the segmentation of the other scan says.
4. Correspondence: Hungarian assignment on a cost of distance, size, class and colour, with gates
   (a chair is never matched to a table both detectors are sure about; nothing is matched across
   more than MAX_MOVE_M) and a cost for leaving an object unmatched.
5. Motion of a matched pair: ICP between the two objects' points (yaw and shift only), from
   several starting turns, so a partly seen object is aligned by the parts both scans have. Its
   thresholds come from the noise: the registration's RMSE, the object ICP's residual, and how
   much a partly observed object's box can wander (a share of its size).
6. Unmatched objects: what the other scan saw where the object is (or was), through that scan's
   own photos and depth buffers:
   - it saw free space through the spot      → REMOVED (or ADDED for an after object),
   - something in front hid the spot          → POSSIBLY_OCCLUDED,
   - no photo looked there                    → NOT_OBSERVED,
   - its surfaces are still there / unclear  → UNCERTAIN.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree

from . import fusion
from .geometry import PERSIST_TOLERANCE_M, sample_depth_buffers, visibility_evidence, yaw_rotation
from .pipeline import Stages, ensure_scene, load_points, registration_input
from .perception import Perception, get_perception
from .registration import apply, inverse, register
from .scan import load_scan
from .schema import ChangeStatus, Comparison, ObjectChange, Registration, Scene, SceneObject

MAX_MOVE_M = 5.0
UNMATCHED_COST = 0.5
"""Per object left unmatched: a pair is matched when its cost is below twice this."""
DISTANCE_SCALE_M = 2.0
"""A move of this many metres costs as much as leaving both objects unmatched (with nothing else different)."""
SURE_LABEL = 0.7
SAME_SHAPE = 0.12
"""A moved object's two point sets fit onto each other within this share of its radius (RMS)."""
"""Two objects both labelled at least this surely, differently, are never the same object."""
PERSISTS = 0.5
"""An object whose points are this much still in place in the other scan has not left."""
MIN_ROTATION_DEG = 12.0
BOX_WANDER = 0.15
"""How far (share of its size) a partly observed object's box centre may move without the object moving."""


@dataclass
class _Object:
    scene: SceneObject
    points: np.ndarray
    """In before coordinates."""
    persistence: float = 0.0


def compare_scans(before_root, after_root, comparison_id: str, perception: Perception | None = None,
                  before_id: str | None = None, after_id: str | None = None) -> Comparison:
    stages = Stages()
    perception = perception or get_perception()
    with stages.stage("scenes"):
        before_scene = ensure_scene(before_root, perception, before_id)
        after_scene = ensure_scene(after_root, perception, after_id)
    with stages.stage("registration") as d:
        registration = register(registration_input(before_root, before_scene), registration_input(after_root, after_scene))
        d.update(status=registration.status, confidence=registration.confidence)
    with stages.stage("correspondence") as d:
        changes = compare_scenes(before_scene, after_scene, load_points(before_root), load_points(after_root), registration,
                                 before_root, after_root, perception)
        d.update(changes=len(changes))
    return Comparison(id=comparison_id, before=before_scene.scan_id, after=after_scene.scan_id, status="ok",
                      units=before_scene.units, registration=registration, changes=changes, stages=stages.done)


def compare_scenes(before: Scene, after: Scene, before_points: dict, after_points: dict, registration: Registration,
                   before_root=None, after_root=None, perception: Perception | None = None) -> list[ObjectChange]:
    metre = 1.0 / before.units.to_metres
    tolerance = PERSIST_TOLERANCE_M * metre
    olds = _objects(before, before_points, None)
    news = _objects(after, after_points, registration)
    before_cloud = before_points["reg_xyz"].astype(float)
    after_cloud = apply(registration, after_points["reg_xyz"].astype(float))
    before_tree, after_tree = cKDTree(before_cloud), cKDTree(after_cloud)
    for o in olds:
        o.persistence = float((after_tree.query(o.points)[0] < tolerance).mean())
    for o in news:
        o.persistence = float((before_tree.query(o.points)[0] < tolerance).mean())

    if registration.status == "failed":
        return [_uncertain(o, "before", before, "registration failed") for o in olds] + \
               [_uncertain(o, "after", after, "registration failed") for o in news]

    pairs = _assign(olds, news, metre)
    changes = []
    matched_old, matched_new = set(), set()
    for i, j, cost in pairs:
        change = _matched_change(olds[i], news[j], before, after, registration, metre, cost)
        if change is not None:
            changes.append(change)
            matched_old.add(i)
            matched_new.add(j)

    other_views = {}
    for i, o in enumerate(olds):
        if i not in matched_old:
            changes.append(_unmatched(o, "before", before, after, registration, metre, other_views, after_root, perception))
    for j, o in enumerate(news):
        if j not in matched_new:
            changes.append(_unmatched(o, "after", before, after, registration, metre, other_views, before_root, perception))
    order = {s: k for k, s in enumerate([ChangeStatus.MOVED, ChangeStatus.ROTATED, ChangeStatus.ADDED, ChangeStatus.REMOVED,
                                         ChangeStatus.MODIFIED, ChangeStatus.POSSIBLY_OCCLUDED, ChangeStatus.UNCERTAIN,
                                         ChangeStatus.NOT_OBSERVED, ChangeStatus.UNCHANGED])}
    return sorted(changes, key=lambda c: (order[c.status], -c.confidence))


def _objects(scene: Scene, points: dict, registration: Registration | None) -> list[_Object]:
    xyz, owner = points["xyz"].astype(float), points["owner"]
    result = []
    for k, o in enumerate(scene.objects):
        own = xyz[owner == int(o.point_ids)]
        if registration is not None:
            own = apply(registration, own)
        result.append(_Object(o, own))
    return result


def _box_centre(o: _Object) -> np.ndarray:
    return (o.points.min(axis=0) + o.points.max(axis=0)) / 2


def _assign(olds: list[_Object], news: list[_Object], metre: float) -> list[tuple[int, int, float]]:
    if not olds or not news:
        return []
    cost = np.full((len(olds), len(news)), np.inf)
    for i, a in enumerate(olds):
        for j, b in enumerate(news):
            cost[i, j] = _pair_cost(a, b, metre)
    # Augment with "unmatched" slots so every object may stay alone.
    n, m = cost.shape
    big = np.full((n + m, m + n), UNMATCHED_COST)
    big[:n, :m] = np.where(np.isfinite(cost), cost, 1e6)
    big[n:, m:] = 0.0
    rows, cols = linear_sum_assignment(big)
    return [(i, j, float(cost[i, j])) for i, j in zip(rows, cols) if i < n and j < m and np.isfinite(cost[i, j])]


def _pair_cost(a: _Object, b: _Object, metre: float) -> float:
    distance = np.linalg.norm(_box_centre(a) - _box_centre(b)) / metre
    if distance > MAX_MOVE_M:
        return np.inf
    la, lb = a.scene.label, b.scene.label
    if la != "object" and lb != "object" and la != lb:
        if min(a.scene.confidence, b.scene.confidence) >= SURE_LABEL:
            return np.inf
        label_cost = 0.5
    else:
        label_cost = 0.0 if la == lb else 0.15
    size_a, size_b = _footprint(a), _footprint(b)
    size_cost = float(np.mean(np.abs(np.log((size_a + 0.05 * metre) / (size_b + 0.05 * metre)))))
    if size_cost > 1.2:
        return np.inf
    colour_cost = 1.0 - float(np.minimum(a.scene.colour_histogram, b.scene.colour_histogram).sum()) if a.scene.colour_histogram and b.scene.colour_histogram else 0.3
    # An object that stayed in place should pair with what is at its place: moving costs.
    still = 0.0 if (a.persistence < PERSISTS and b.persistence < PERSISTS) else 0.2 * distance
    return distance / DISTANCE_SCALE_M + 0.4 * size_cost + label_cost + 0.3 * colour_cost + still


def _footprint(o: _Object) -> np.ndarray:
    """Sorted horizontal extents and height: compare sizes regardless of orientation."""
    extent = np.ptp(o.points, axis=0)
    return np.array(sorted(extent[[0, 2]]) + [extent[1]])


def _matched_change(a: _Object, b: _Object, before: Scene, after: Scene, registration: Registration, metre: float, cost: float) -> ObjectChange | None:
    yaw, shift, residual, pivot = _object_icp(a.points, b.points, metre, b.scene.yaw + registration.yaw_degrees * np.pi / 180 - a.scene.yaw)
    centre_a = _box_centre(a)
    centre_b = yaw_rotation(yaw) @ (centre_a - pivot) + pivot + shift
    translation = centre_b - centre_a
    distance = float(np.linalg.norm(translation))
    radius = float(np.linalg.norm(np.ptp(a.points, axis=0)[[0, 2]]) / 2)
    noise = float(np.hypot(registration.inlier_rmse, residual))
    move_threshold = max(3 * noise, BOX_WANDER * 2 * radius, 0.05 * metre)
    rotation = float(np.degrees(np.angle(np.exp(1j * yaw))))
    rotation_threshold = max(MIN_ROTATION_DEG, np.degrees(3 * noise / max(radius, 1e-9)))
    evidence = {"cost": round(cost, 3), "icp_residual": residual, "persistence_before": round(a.persistence, 3),
                "persistence_after": round(b.persistence, 3), "move_threshold": move_threshold,
                "rotation_threshold_deg": round(rotation_threshold, 1)}

    evidence["shape_residual"] = round(residual / max(radius, 1e-9), 3)
    if distance > move_threshold:
        if a.persistence >= PERSISTS or b.persistence >= PERSISTS:
            return None  # its old place is still occupied: not this object moving; judge both alone
        if residual > SAME_SHAPE * radius:
            return None  # the two do not have one shape: two different objects, judge both alone
        status = ChangeStatus.MOVED
    elif abs(rotation) > rotation_threshold:
        status = ChangeStatus.ROTATED
    else:
        status = ChangeStatus.UNCHANGED
    confidence = registration.confidence * min(1.0, 1.2 - cost) * min(1.0, 0.5 + 0.5 * min(a.scene.confidence, b.scene.confidence) / 0.6)
    return ObjectChange(
        status=status, label=_label(a.scene, b.scene), persistent_id=a.scene.persistent_id or f"{before.scan_id}/{a.scene.id}",
        before=a.scene.id, after=b.scene.id, before_centre=_vec(centre_a), after_centre=_vec(centre_b),
        before_yaw=a.scene.yaw, after_yaw=float(a.scene.yaw + yaw), size=_vec(np.ptp(a.points, axis=0)),
        translation=_vec(translation), distance=distance, distance_m=_metres(distance, before),
        rotation_degrees=rotation, size_change=_size_change(a, b), confidence=round(float(np.clip(confidence, 0, 1)), 3),
        evidence=evidence,
    )


def _object_icp(source: np.ndarray, target: np.ndarray, metre: float, box_turn: float = 0.0, iterations: int = 25) -> tuple[float, np.ndarray, float, np.ndarray]:
    """Yaw (about the source's centroid) and shift that put `source` on `target`, and the RMS of the
    best 70% of matches. Starts from four turns so a symmetric box can turn by 90° or 180°;
    near-equal fits prefer the smallest turn."""
    rng = np.random.default_rng(0)
    source = source[rng.choice(len(source), min(len(source), 1500), replace=False)]
    target_tree = cKDTree(target)
    pivot = source.mean(axis=0)
    results = []
    # Starts: no turn, the turn between the two oriented boxes, and both plus quarter turns.
    for start in [q + base for base in (0.0, box_turn) for q in (0.0, np.pi / 2, np.pi, -np.pi / 2)]:
        yaw, shift = start, target.mean(axis=0) - pivot
        for _ in range(iterations):
            placed = (source - pivot) @ yaw_rotation(yaw).T + pivot + shift
            distance, nearest = target_tree.query(placed)
            keep = distance <= np.quantile(distance, 0.7)
            p, q = source[keep] - pivot, target[nearest[keep]] - pivot
            # Best yaw and shift for these pairs (2D Kabsch on the floor plan, height shift separately).
            pc, qc = p.mean(axis=0), q.mean(axis=0)
            dp, dq = p - pc, q - qc
            dot = dp[:, 0] @ dq[:, 0] + dp[:, 2] @ dq[:, 2]
            cross = dp[:, 2] @ dq[:, 0] - dp[:, 0] @ dq[:, 2]
            new_yaw = float(np.arctan2(cross, dot))
            new_shift = qc - yaw_rotation(new_yaw) @ pc
            done = abs(new_yaw - yaw) < 1e-4 and np.linalg.norm(new_shift - shift) < 1e-4 * metre
            yaw, shift = new_yaw, new_shift
            if done:
                break
        placed = (source - pivot) @ yaw_rotation(yaw).T + pivot + shift
        distance = target_tree.query(placed)[0]
        residual = float(np.sqrt(np.mean(np.sort(distance)[: int(0.7 * len(distance))] ** 2)))
        results.append((residual, yaw, shift))
    best = min(r[0] for r in results)
    close = [r for r in results if r[0] <= best * 1.05 + 0.002 * metre]
    residual, yaw, shift = min(close, key=lambda r: abs(np.angle(np.exp(1j * r[1]))))
    return yaw, shift, residual, pivot


def _unmatched(o: _Object, which: str, before: Scene, after: Scene, registration: Registration, metre: float,
               views_cache: dict, other_root, perception: Perception | None = None) -> ObjectChange:
    if o.persistence >= PERSISTS:
        # Its geometry is still where it was in the other scan: not gone, just not segmented there.
        return _single(o, which, before, after, ChangeStatus.UNCHANGED, 0.5 * registration.confidence,
                       {"persistence": round(o.persistence, 3), "reason": "geometry still in place in the other scan"})
    evidence = _visibility_evidence(o, which, before, after, registration, metre, views_cache, other_root)
    evidence["persistence"] = round(o.persistence, 3)
    seen = evidence.get("in_view", 0.0)
    if other_root is None or seen < 0.3:
        status, confidence = ChangeStatus.NOT_OBSERVED, 0.5
    elif evidence["free"] >= 0.5:
        status = ChangeStatus.REMOVED if which == "before" else ChangeStatus.ADDED
        confidence = evidence["free"] * min(1.0, evidence["views"] / 3)
        # The other scan's surfaces can miss thin things (chair legs, a gap in the points) and so "see
        # through" an object that is still there. Ask the detector about the best photos of the spot.
        still = _redetect(o, which, registration, views_cache, perception) if o.scene.label != "object" and perception else None
        if still is not None:
            status, confidence = ChangeStatus.UNCERTAIN, 0.4
            evidence["redetected"] = still
    elif evidence["occluded"] >= 0.4:
        status, confidence = ChangeStatus.POSSIBLY_OCCLUDED, evidence["occluded"]
    else:
        status, confidence = ChangeStatus.UNCERTAIN, 0.3
    confidence *= registration.confidence * min(1.0, 0.5 + 0.5 * o.scene.confidence / 0.6)
    return _single(o, which, before, after, status, confidence, evidence)


def _visibility_evidence(o: _Object, which: str, before: Scene, after: Scene, registration: Registration, metre: float,
                         views_cache: dict, other_root) -> dict:
    """How the other scan's photos saw the object's spot. Points are in before coordinates."""
    if other_root is None:
        return {"in_view": 0.0}
    other = "after" if which == "before" else "before"
    if other not in views_cache:
        scan = load_scan(other_root)
        other_metre = metre if other == "before" else metre / registration.scale
        views_cache[other] = (scan, fusion.view_buffers(scan, other_metre), other_metre)
    _, buffers, other_metre = views_cache[other]
    points = o.points if other == "before" else inverse(registration, o.points)
    return visibility_evidence(len(points), sample_depth_buffers(points, buffers), PERSIST_TOLERANCE_M * other_metre)


REDETECT_PHOTOS = 3


def _redetect(o: _Object, which: str, registration: Registration, views_cache: dict, perception: Perception) -> dict | None:
    """Run the detector on the other scan's photos that see the object's spot best; return the
    evidence if it still finds the same class there (inside its mask: ≥40% of the spot's points)."""
    other = "after" if which == "before" else "before"
    scan, buffers, other_metre = views_cache[other]
    points = o.points if other == "before" else inverse(registration, o.points)
    ranked = []
    for k, (view, (small, buffer)) in enumerate(zip(scan.views, buffers)):
        seen, pixels = fusion.visible(view.camera, small, buffer, points, fusion.VISIBILITY_TOLERANCE_M * other_metre * 3)
        if seen.mean() >= 0.5:
            spread = float(np.prod(np.ptp(pixels[seen], axis=0)))
            ranked.append((spread, k, seen, pixels))
    for _, k, seen, pixels in sorted(ranked, key=lambda r: -r[0])[:REDETECT_PHOTOS]:
        image = scan.views[k].image()
        if image is None:
            continue
        for found in perception.detect(image):
            if found.label != o.scene.label:
                continue
            h, w = found.mask.shape
            inside = found.mask[np.clip(pixels[seen, 1].astype(int), 0, h - 1), np.clip(pixels[seen, 0].astype(int), 0, w - 1)]
            if inside.mean() >= 0.4:
                return {"frame": scan.views[k].name, "label": found.label, "score": round(found.score, 3), "covered": round(float(inside.mean()), 3)}
    return None


def _single(o: _Object, which: str, before: Scene, after: Scene, status: ChangeStatus, confidence: float, evidence: dict) -> ObjectChange:
    centre = _vec(_box_centre(o))
    scene = before if which == "before" else after
    persistent = o.scene.persistent_id or f"{scene.scan_id}/{o.scene.id}"
    return ObjectChange(
        status=status, label=o.scene.label, persistent_id=persistent,
        before=o.scene.id if which == "before" else None, after=o.scene.id if which == "after" else None,
        before_centre=centre if which == "before" else None, after_centre=centre if which == "after" else None,
        before_yaw=o.scene.yaw if which == "before" else None, after_yaw=o.scene.yaw if which == "after" else None,
        size=_vec(np.ptp(o.points, axis=0)), confidence=round(float(np.clip(confidence, 0, 1)), 3), evidence=evidence,
    )


def _uncertain(o: _Object, which: str, scene: Scene, reason: str) -> ObjectChange:
    return ObjectChange(status=ChangeStatus.UNCERTAIN, label=o.scene.label, persistent_id=o.scene.persistent_id or f"{scene.scan_id}/{o.scene.id}",
                        before=o.scene.id if which == "before" else None, after=o.scene.id if which == "after" else None,
                        confidence=0.0, evidence={"reason": reason})


def _label(a: SceneObject, b: SceneObject) -> str:
    if a.label == "object":
        return b.label
    if b.label == "object" or a.confidence >= b.confidence:
        return a.label
    return b.label


def _size_change(a: _Object, b: _Object) -> float:
    va, vb = np.prod(np.ptp(a.points, axis=0)), np.prod(np.ptp(b.points, axis=0))
    return round(float(vb / va - 1), 3) if va > 0 else 0.0


def _metres(length: float, scene: Scene) -> float | None:
    return None if scene.units.kind == "model" else round(length * scene.units.to_metres, 3)


def _vec(v) -> tuple[float, float, float]:
    return tuple(float(x) for x in v)
