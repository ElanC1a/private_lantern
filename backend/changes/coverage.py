"""Which part of the room both scans reached: changes are only reported there.

A recording that skipped a corner, a doorway or half the room has no points there, so everything
the other recording saw in that area would otherwise come out as `missing` or `new`. This guard
keeps a candidate cluster only if most of it lies in the area both scans cover.

Coverage is judged on the floor plan (x and z, the scans are Y-up), not in 3D: a removed object
leaves an empty volume in the after scan by definition, but the floor and walls around it are
still seen, so its footprint is covered. Small differences between the two footprints count as
covered by both, since two recordings of the same area never sample it the same way:

1. Each scan's footprint is closed: gaps up to about `CLOSE_RADIUS` cells wide (a sparse floor,
   the strip behind a chair) count as seen.
2. The shared area is where both footprints meet. A patch only one scan covers counts as shared
   too while it is narrow (no disk of `NARROW` cells fits in it): one recording reaching a little
   further along a wall or into a doorway, or a hole where the floor was sampled sparsely, is not
   a part of the room the other missed. A whole corner or the far end of the room is not narrow.
3. The shared area grows by `MARGIN` cells for the alignment and position uncertainty.

Gap fill (AR models' points of tier 1 or 2, made only where the scan's core saw nothing, up to
25 cm off) counts as seen with less weight (`coverage_weights`): a cell is in a footprint once
its points' weights add up to 1. A core point weighs 1, a gap point the chance that it lies in the
cell it falls in, about (cell / error)^2 when its error is larger than the cell.

What it does not see: an area both scans reached but one of them saw only partly (a wall filmed
at floor height only, furniture hiding what is behind it). That needs the camera poses (which
frames looked at a point, and whether something was in front), not only the points.
"""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

CELL = 0.05
"""Floor plan cell width, as a fraction of the room radius (about 20 cm in an 8 m room)."""
CLOSE_RADIUS = 2
"""Gaps in one scan's footprint up to about twice this many cells wide count as seen."""
NARROW = 3
"""A patch only one scan covers counts as shared unless a disk of this radius (in cells) fits in
it: patches up to about 0.3 room radius wide (about 1.2 m in an 8 m room) count as shared, after
the closing of step 1 has already shrunk holes by about 2 × CLOSE_RADIUS cells."""
MARGIN = 1
"""Cells added around the shared area for alignment and position uncertainty."""
KEEP_FRACTION = 0.5
"""A cluster is kept when at least this share of its points lies in the shared area."""


@dataclass(frozen=True)
class SharedArea:
    """The floor plan both scans cover, on a grid of `cell`-wide squares starting at `origin` (x, z)."""

    origin: np.ndarray
    cell: float
    mask: np.ndarray

    def contains(self, points: np.ndarray) -> np.ndarray:
        """For each XYZ row: does it lie over the shared area?"""
        index = np.floor((points[:, [0, 2]] - self.origin) / self.cell).astype(int)
        inside = np.all((index >= 0) & (index < self.mask.shape), axis=1)
        result = np.zeros(len(points), dtype=bool)
        result[inside] = self.mask[index[inside, 0], index[inside, 1]]
        return result

    def keeps(self, cluster: np.ndarray) -> bool:
        return self.contains(cluster).mean() >= KEEP_FRACTION


def _disk(radius: int) -> np.ndarray:
    offsets = np.arange(-radius, radius + 1)
    return offsets[:, None] ** 2 + offsets[None, :] ** 2 <= radius * radius


TIER_ERRORS = {1: 0.10, 2: 0.25}
"""Typical error (metres) of a gap point that does not state its own."""


def coverage_weights(errors: np.ndarray, tiers: np.ndarray, radius: float) -> np.ndarray | None:
    """How much each point counts on the floor plan: 1 for core points (tier 0), at most
    (cell / error)^2 for gap fill. None when there is no gap fill (every point counts fully)."""
    gap = tiers > 0
    if not gap.any():
        return None
    fallback = np.where(tiers[gap] == 1, TIER_ERRORS[1], TIER_ERRORS[2])
    error = np.where(np.isfinite(errors[gap]), errors[gap], fallback)
    weights = np.ones(len(tiers))
    weights[gap] = np.minimum(1.0, (CELL * radius / np.maximum(error, 1e-9)) ** 2)
    return weights


def shared_area(before: np.ndarray, after: np.ndarray, radius: float,
                weights: tuple[np.ndarray | None, np.ndarray | None] = (None, None)) -> SharedArea:
    """`before` and `after` are XYZ rows in one frame; `radius` the room radius in its units.
    `weights` per scan: how much each point counts (`coverage_weights`); None: all of them fully."""
    cell = CELL * radius
    pad = max(CLOSE_RADIUS, NARROW) + MARGIN + 1  # so closing and growing never run into the grid's edge
    plan = np.vstack((before, after))[:, [0, 2]]
    origin = plan.min(axis=0) - pad * cell
    shape = tuple(np.floor((plan.max(axis=0) - origin) / cell).astype(int) + pad + 1)

    def footprint(points: np.ndarray, weight: np.ndarray | None) -> np.ndarray:
        grid = np.zeros(shape, dtype=bool)
        index = np.floor((points[:, [0, 2]] - origin) / cell).astype(int)
        if weight is None:
            grid[index[:, 0], index[:, 1]] = True
        else:
            total = np.zeros(shape)
            np.add.at(total, (index[:, 0], index[:, 1]), weight)
            grid = total >= 1 - 1e-9
        return ndimage.binary_closing(grid, structure=_disk(CLOSE_RADIUS))

    first, second = footprint(before, weights[0]), footprint(after, weights[1])
    shared = first & second
    one_only = first ^ second
    shared |= one_only & ~ndimage.binary_opening(one_only, structure=_disk(NARROW))
    shared = ndimage.binary_dilation(shared, structure=_disk(MARGIN))
    return SharedArea(origin, cell, shared)
