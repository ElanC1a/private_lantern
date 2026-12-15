"""3D object instances: which of the room's points belong together, and each object's box.

Two sources, merged in fusion.py:
- geometry (always): the points that are not floor, ceiling or wall, thinned to a voxel grid and
  split into connected parts. Objects that touch (a chair pushed under a table) stay one part.
- perception (when a detector ran): masks lifted into 3D, which also split touching objects and
  name them.

Object properties come only from observed points: an oriented box on the floor plan (yaw, width,
depth from the minimum-area rectangle), height from the points' height range. Nothing is
completed: a chair seen from one side has a thin box, and `observed_bounds` says so.
"""

from dataclasses import dataclass

import cv2
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

VOXEL_M = 0.03
"""Object points are thinned to one per cube of this size."""
LINK_M = 0.07
"""Points closer than this are one object (geometry only)."""
MIN_OBJECT_M = 0.12
"""An object is at least this long along its largest side."""
MIN_POINTS = 40


def voxel_thin(points: np.ndarray, colours: np.ndarray, size: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One point per voxel (the first), its colour, and for every input point the kept index."""
    keys = np.floor(points / size).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    return points[first], colours[first], inverse.ravel()


def components(points: np.ndarray, link: float) -> np.ndarray:
    """Connected-component id per point, points within `link` being connected."""
    if len(points) == 0:
        return np.zeros(0, int)
    pairs = cKDTree(points).query_pairs(link, output_type="ndarray")
    graph = coo_matrix((np.ones(len(pairs), bool), (pairs[:, 0], pairs[:, 1])), shape=(len(points), len(points)))
    return connected_components(graph, directed=False)[1]


def geometric_instances(points: np.ndarray, metre: float, structure=None) -> list[np.ndarray]:
    """Indices into `points` of each geometric object, largest first. With the room's
    `structure`, parts that are flat on a wall (pictures, boards, wall ripples) or on the floor
    (rugs) are left out: they belong to the structure."""
    labels = components(points, LINK_M * metre)
    groups = [np.flatnonzero(labels == k) for k in np.unique(labels)]
    groups = [g for g in groups if len(g) >= MIN_POINTS and _longest_side(points[g]) >= MIN_OBJECT_M * metre]
    if structure is not None:
        groups = [g for g in groups if not _flat_on_structure(points[g], structure, metre)]
    return sorted(groups, key=len, reverse=True)


FLAT_M = 0.08
"""Thinner than this against a wall or the floor: part of it, not an object."""


def _flat_on_structure(points: np.ndarray, structure, metre: float) -> bool:
    if np.percentile(points[:, 1], 95) - structure.floor < FLAT_M * metre:
        return True
    plan = points[:, [0, 2]]
    for plane in structure.planes:
        if plane.kind != "wall":
            continue
        normal = np.array([plane.normal[0], plane.normal[2]])
        signed = plan @ normal - plane.offset
        thickness = np.percentile(signed, 95) - np.percentile(signed, 5)
        if thickness < FLAT_M * metre and np.median(np.abs(signed)) < 2.5 * FLAT_M * metre:
            return True
    return False


@dataclass
class Box:
    centre: np.ndarray
    yaw: float
    size: np.ndarray
    """Width along yaw, height, depth."""
    low: np.ndarray
    high: np.ndarray


def oriented_box(points: np.ndarray) -> Box:
    """Minimum-area rectangle on the floor plan, height from the points. yaw ∈ [0, π)."""
    plan = points[:, [0, 2]].astype(np.float32)
    (cx, cz), (w, d), angle = cv2.minAreaRect(plan)
    yaw = np.radians(angle)
    # minAreaRect's angle turns x towards z; the twin's yaw (geometry.yaw_rotation) turns x towards -z.
    yaw = float((-yaw) % np.pi)
    low_y, high_y = np.percentile(points[:, 1], [1, 99])
    return Box(np.array([cx, (low_y + high_y) / 2, cz]), yaw, np.array([w, high_y - low_y, d]),
               points.min(axis=0), points.max(axis=0))


def colour_descriptor(colours: np.ndarray, bins: tuple[int, int] = (12, 4)) -> tuple[np.ndarray, np.ndarray]:
    """Median sRGB colour (0–1) and a normalised hue/saturation histogram of the points."""
    rgb = colours.reshape(-1, 1, 3).astype(np.uint8)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV_FULL).reshape(-1, 3).astype(float)
    histogram, _, _ = np.histogram2d(hsv[:, 0], hsv[:, 1], bins=bins, range=((0, 256), (0, 256)))
    histogram = histogram.ravel()
    return np.median(colours, axis=0) / 255.0, histogram / max(histogram.sum(), 1)


def _longest_side(points: np.ndarray) -> float:
    return float(np.max(np.ptp(points, axis=0)))
