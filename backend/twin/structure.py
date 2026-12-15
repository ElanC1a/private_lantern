"""The room's structure (floor, ceiling, walls) and its units.

Units: AR scans are in metres. A classic scan has no scale, but the photos were taken with a phone
held at a fairly constant height, so the median camera height above the floor gives one
(PHONE_HEIGHT_M, ±15%). Every tolerance in the twin is set in metres and converted with it, so
the same thresholds work for both kinds of scan.

Structure, from points with normals (+y up):
- floor: the densest low height among points facing up; ceiling likewise among points facing down
  (often missing: phones rarely look up).
- walls: points facing sideways, as lines on the floor plan found by RANSAC, at any angle.
  A wall must be long (WALL_MIN_LENGTH_M) and reach up (WALL_MIN_HEIGHT_M), so the side of a
  cabinet is not a wall.
"""

from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .geometry import room_frame
from .schema import Plane, Structure, Units

PHONE_HEIGHT_M = 1.45
PHONE_HEIGHT_UNCERTAINTY = 0.15
WALL_MIN_LENGTH_M = 1.2
WALL_MIN_HEIGHT_M = 1.2
PLANE_TOLERANCE_M = 0.05
WALL_BAND_M = 0.10
"""Points this close to a wall are the wall: fused surfaces ripple by a few centimetres."""
MAX_BEHIND_WALL = 0.05
"""Share of the points that may lie behind a wall (outside the room)."""


def estimate_units(metric: bool, camera_heights: np.ndarray, floor: float) -> Units:
    if metric:
        return Units(kind="metres", to_metres=1.0, uncertainty=0.02)
    height = float(np.median(camera_heights) - floor)
    if not np.isfinite(height) or height <= 0:
        return Units(kind="model", to_metres=1.0, uncertainty=1.0)
    return Units(kind="estimated-metres", to_metres=PHONE_HEIGHT_M / height, uncertainty=PHONE_HEIGHT_UNCERTAINTY)


def estimate_normals(points: np.ndarray, k: int = 12) -> np.ndarray:
    """Unit normals from the k nearest neighbours (PCA), oriented upward-ish is not attempted."""
    tree = cKDTree(points)
    _, neighbours = tree.query(points, k=min(k, len(points)))
    local = points[neighbours] - points[neighbours].mean(axis=1, keepdims=True)
    covariance = np.einsum("nki,nkj->nij", local, local)
    _, vectors = np.linalg.eigh(covariance)
    return vectors[:, :, 0]


@dataclass
class StructureResult:
    structure: Structure
    is_structure: np.ndarray
    """Per point: on the floor, ceiling or a wall."""


def find_structure(points: np.ndarray, normals: np.ndarray, metre: float, rng: np.random.Generator | None = None) -> StructureResult:
    """`metre`: one metre in model units (1 / Units.to_metres)."""
    rng = rng or np.random.default_rng(0)
    tolerance = PLANE_TOLERANCE_M * metre
    up = np.abs(normals[:, 1])
    floor_guess, _ = room_frame(points)

    floor = _dense_height(points[(normals[:, 1] != 0) & (up > 0.85)][:, 1], low=True, tolerance=tolerance) or floor_guess
    top_candidates = points[(up > 0.85) & (points[:, 1] > floor + 1.8 * metre)][:, 1]
    ceiling = _dense_height(top_candidates, low=False, tolerance=tolerance) if len(top_candidates) > 50 else None

    is_floor = (np.abs(points[:, 1] - floor) < tolerance) | (points[:, 1] < floor)
    is_ceiling = np.zeros(len(points), bool) if ceiling is None else (np.abs(points[:, 1] - ceiling) < tolerance) | (points[:, 1] > ceiling)
    planes = [_horizontal("floor", floor, points[is_floor])]
    if ceiling is not None:
        planes.append(_horizontal("ceiling", ceiling, points[is_ceiling]))

    sideways = (up < 0.3) & ~is_floor & ~is_ceiling
    is_wall = np.zeros(len(points), bool)
    plan = points[:, [0, 2]]
    for normal, offset in _walls(points[sideways], metre, tolerance, rng):
        signed = plan @ normal - offset
        side = np.sign(np.median(signed))  # the room is on this side
        behind = signed * side < -tolerance
        # A wall bounds the room: only a little of the scan (seen through a window or doorway) is
        # behind it. A large flat side in the middle of the room (a cabinet, a board) is no wall.
        if behind.mean() > MAX_BEHIND_WALL:
            continue
        on_wall = (np.abs(signed) < WALL_BAND_M * metre) & ~is_floor & ~is_ceiling
        is_wall |= on_wall | behind
        members = points[on_wall]
        if len(members):
            planes.append(Plane(kind="wall", normal=(float(normal[0]), 0.0, float(normal[1])), offset=float(offset),
                                num_points=int(on_wall.sum()), extent=_box(members)))
    return StructureResult(Structure(floor=float(floor), ceiling=None if ceiling is None else float(ceiling), planes=planes),
                           is_floor | is_ceiling | is_wall)


def _dense_height(heights: np.ndarray, low: bool, tolerance: float) -> float | None:
    """The height with the most points within ±tolerance, among the lowest (or highest) third."""
    if len(heights) < 20:
        return None
    lo, hi = np.percentile(heights, [0.5, 99.5])
    bins = np.arange(lo, hi + tolerance, tolerance)
    if len(bins) < 2:
        return float(np.median(heights))
    counts, edges = np.histogram(heights, bins)
    third = max(len(counts) // 3, 1)
    window = slice(0, third) if low else slice(len(counts) - third, len(counts))
    index = np.argmax(counts[window]) + window.start
    return float((edges[index] + edges[index + 1]) / 2)


def _walls(points: np.ndarray, metre: float, tolerance: float, rng: np.random.Generator, max_walls: int = 12):
    """Lines n · (x, z) = d on the floor plan, with enough support, longest first."""
    plan = points[:, [0, 2]]
    heights = points[:, 1]
    remaining = np.ones(len(plan), bool)
    walls = []
    for _ in range(max_walls):
        candidates = np.flatnonzero(remaining)
        if len(candidates) < 30:
            break
        best, best_support = None, None
        for _ in range(200):
            a, b = plan[rng.choice(candidates, 2, replace=False)]
            direction = b - a
            length = np.linalg.norm(direction)
            if length < 0.2 * metre:
                continue
            normal = np.array([-direction[1], direction[0]]) / length
            offset = normal @ a
            support = remaining & (np.abs(plan @ normal - offset) < tolerance)
            if best_support is None or support.sum() > best_support.sum():
                best, best_support = (normal, offset), support
        if best is None or best_support.sum() < 30:
            break
        normal, offset = best
        along = plan[best_support] @ np.array([-normal[1], normal[0]])
        span = np.percentile(along, 98) - np.percentile(along, 2)
        rise = np.percentile(heights[best_support], 98) - np.percentile(heights[best_support], 2)
        remaining &= ~best_support
        if span >= WALL_MIN_LENGTH_M * metre and rise >= WALL_MIN_HEIGHT_M * metre:
            walls.append(best)
    return walls


def _horizontal(kind: str, height: float, members: np.ndarray) -> Plane:
    normal = (0.0, 1.0, 0.0) if kind == "floor" else (0.0, -1.0, 0.0)
    offset = height if kind == "floor" else -height
    return Plane(kind=kind, normal=normal, offset=float(offset), num_points=len(members),
                 extent=_box(members) if len(members) else ((0.0, height, 0.0), (0.0, height, 0.0)))


def _box(points: np.ndarray):
    low, high = points.min(axis=0), points.max(axis=0)
    return (tuple(map(float, low)), tuple(map(float, high)))
