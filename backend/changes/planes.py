"""The floor both scans saw: its unmatched patches are not changes (CompareOptions.floor_plane).

Two reconstructions of the same floor never land on exactly the same surface: they disagree by a
few centimetres in patches (the desk pair: 2-3 cm typical, 8.5 cm at p90), more on a glossy floor,
which also leaves mirror images below it. Where they disagree by more than the tolerance, the
floor's points come out unmatched in bands, and an object standing on it is clustered together
with them. An object, though, has to stand out of the floor; its lowest few centimetres are not
what tells it apart. So unmatched points within the floor's band, or below it, are left out before
clustering.

The floor is found locally, not as one plane: lecture halls have tiers (HG E5's floor spans 70 cm)
and a single densest height picks a row of desks there. On a grid of COLUMN metres on the floor
plan, a column's floor is the LOW_QUANTILE height of both scans' points in it; a point's floor is
the lowest column floor within one column around it (where the floor itself is hidden under a
table or an object, a neighbouring column shows it). The band is a cell, at most MAX_BAND metres.

Walls were tried as well (vertical planes by RANSAC on the floor plan, as twin/structure.py finds
them) and left out: on the demo rooms they cost hits (tables and crates near the tent's wall lost
their back half, and a fragment then paired wrongly) and on the desk pair they removed no more
false alarms than the floor alone.
"""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

COLUMN = 0.5
"""Metres: the floor plan grid on which the floor's height is found."""
LOW_QUANTILE = 0.1
"""A column's floor: this quantile of the heights in it (the lowest points can be mirror images)."""
MIN_COLUMN_POINTS = 5
MAX_BAND = 0.10
"""Metres: the band above the floor is one cell, at most this (in a hall with 25 cm cells, a crate
would lose most of its height)."""


@dataclass(frozen=True)
class Floor:
    origin: np.ndarray
    column: float
    heights: np.ndarray
    """Per floor plan column (x, z): the floor's height under it, +inf where unknown."""
    band: float

    def contains(self, points: np.ndarray) -> np.ndarray:
        """For each XYZ row: within the band of the floor under it, or below it."""
        index = np.floor((points[:, [0, 2]] - self.origin) / self.column).astype(int)
        index = np.clip(index, 0, np.array(self.heights.shape) - 1)
        return points[:, 1] < self.heights[index[:, 0], index[:, 1]] + self.band


def find_floor(before: np.ndarray, after: np.ndarray, cell: float, metre: float = 1.0) -> Floor | None:
    """The floor of both scans (XYZ rows in one frame, +y up), or None if there are too few points;
    `cell` the comparison's cell, `metre` one metre in the points' units."""
    points = np.vstack((before, after))
    if len(points) < 50:
        return None
    column = COLUMN * metre
    origin = points[:, [0, 2]].min(axis=0)
    index = np.floor((points[:, [0, 2]] - origin) / column).astype(int)
    shape = tuple(index.max(axis=0) + 1)
    flat = np.ravel_multi_index(tuple(index.T), shape)
    order = np.argsort(flat, kind="stable")
    keys, starts, counts = np.unique(flat[order], return_index=True, return_counts=True)
    heights = np.full(shape, np.inf)
    for key, start, count in zip(keys, starts, counts):
        if count >= MIN_COLUMN_POINTS:
            heights.flat[key] = np.quantile(points[order[start:start + count], 1], LOW_QUANTILE)
    heights = ndimage.minimum_filter(heights, size=3, mode="nearest")
    return Floor(origin, column, heights, min(cell, MAX_BAND * metre))
