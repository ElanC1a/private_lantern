"""Find groups of points seen in only one of two aligned scans."""

from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from models import Change, RoomModel

from .alignment import Alignment, _normals
from .coverage import coverage_weights, shared_area
from .options import ERROR_SIGMAS, GAP_ERROR_SCALE, CompareOptions, point_info
from .planes import find_floor

REFERENCE_HEIGHT = 2.6
"""Metres that the height of a scan without scale (classic scans) stands for: from its 2nd to its
98th height percentile, about floor to ceiling. For lengths set in metres (the longest partial
move, size names) that must also work on unscaled pairs. On the four demo rooms (2.8-3.6 m tall)
this estimates the scale within 40%; the room's radius would be off by 2x (a hall and a bedroom
differ far more in floor size than in height)."""


def metres(points: np.ndarray, metric: bool) -> float:
    """One metre in the units of `points` (XYZ rows, +y up): 1 for AR scans, else estimated."""
    if metric or len(points) < 2:
        return 1.0
    low, high = np.quantile(points[:, 1], [0.02, 0.98])
    return float(high - low) / REFERENCE_HEIGHT if high > low else 1.0


CELL_SPACINGS = 2.0
CELL_NOISES = 4.0
METRIC_CELL = (0.03, 0.25)
"""metric_cell: CELL_SPACINGS point spacings or CELL_NOISES pair noises, whichever is larger,
within these bounds (metres), and never more than 3% of the room's radius (the cell before)."""

FADE = 0.4
FADE_RADIUS_CELLS = 2.0
"""A before point is faded when the after scan has fewer than FADE times the points around it
(within FADE_RADIUS_CELLS cells) that the before scan has, relative to the two scans' usual ratio."""


def _clusters(points: np.ndarray, cell_size: float) -> list[np.ndarray]:
    return [points[group] for group in _cluster_indices(points, cell_size)]


def _cluster_indices(points: np.ndarray, cell_size: float) -> list[np.ndarray]:
    """Indices into `points` of each group of touching occupied cells with enough points."""
    min_points = 10
    if len(points) < min_points:
        return []

    # Connect touching occupied cells. Each cell has at most 26 neighbours even if
    # thousands of points land in one cell.
    cells = np.floor((points - points.min(axis=0)) / cell_size)
    occupied, point_cell = np.unique(cells, axis=0, return_inverse=True)
    pairs = cKDTree(occupied).query_pairs(1, p=np.inf, output_type="ndarray")
    graph = coo_matrix(
        (np.ones(len(pairs), dtype=bool), (pairs[:, 0], pairs[:, 1])),
        shape=(len(occupied), len(occupied)),
    )
    count, cell_group = connected_components(graph, directed=False)
    point_group = cell_group[point_cell]
    sizes = np.bincount(point_group, minlength=count)
    ordered = np.argsort(point_group, kind="stable")
    groups = np.split(ordered, np.cumsum(sizes[:-1]))
    return [group for group in groups if len(group) >= min_points]


@dataclass
class Clusters:
    """What find_clusters found, in before coordinates."""

    missing: list[np.ndarray]
    new: list[np.ndarray]
    missing_gap: list[float] = field(default_factory=list)
    """Per cluster: the share of its points that are gap fill (tier > 0); 0 for models without tiers."""
    new_gap: list[float] = field(default_factory=list)
    faded: list[np.ndarray] = field(default_factory=list)
    """Before points that the after scan still has, but far fewer of (a ghost: an object taken
    away but not completely from the after model). Only the old place of a move (matching.py)."""
    metre: float = 1.0
    """One metre in model units: 1 for AR pairs, else estimated from the scan's height (`metres`)."""
    cell: float = 0.0


def candidate_clusters(
    before: RoomModel, after: RoomModel, after_to_before: Alignment, *, shared_only: bool = True,
    options: CompareOptions = CompareOptions(), metric: bool = False,
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Return before-only and after-only point clusters, both in before coordinates.

    With `shared_only`, only clusters over the part of the room both scans reached (coverage.py).
    Points carry their errors and tiers (`find_clusters`). `metric`: both models are in metres (AR
    scans).
    """
    found = find_clusters(before, after, after_to_before, shared_only=shared_only, options=options, metric=metric)
    return found.missing, found.new


def metric_cell(before: np.ndarray, after: np.ndarray, noise: float, radius: float = np.inf) -> float:
    """The cell for a pair in metres (`find_clusters`): wide enough that neighbouring
    points of one surface touch (CELL_SPACINGS times the typical spacing: the 4th neighbour's
    distance, as `_unmatched_index` measures it) and that the two scans' disagreement stays within it
    (CELL_NOISES times pair_noise: two reconstructions disagree in patches, not point by point, so
    its tails reach far beyond the typical value), within METRIC_CELL, and never coarser than 3% of
    the room's `radius`. So it only matters in large rooms: the stuz2 hall gets 25 cm instead of
    42 (its pair noise is 21 cm), a 30 x 20 m hall scanned twice with desk-like noise 13 cm instead
    of 55; in the desk bedroom (5.3 cm) and HG E5 (11 cm) it stays as it was. Smaller cells there
    split small objects into pieces and turned the scans' patchy disagreement into reports."""
    spacings = [np.median(cKDTree(points).query(points[:: max(1, len(points) // 5000)], k=[5])[0][:, 0])
                for points in (before, after) if len(points) >= 5]
    spacing = float(np.median(spacings)) if spacings else 0.0
    low, high = METRIC_CELL
    cell = float(np.clip(max(CELL_SPACINGS * spacing, CELL_NOISES * noise), low, high))
    return min(cell, 0.03 * radius)


def _faded(before: np.ndarray, after: np.ndarray, cell: float) -> list[np.ndarray]:
    """Clusters of before points around which the after scan has kept only a thin share of the
    points (FADE): where an object was taken away but the after model kept a ghost of it. Their
    after neighbours are counted in the before frame."""
    if len(before) < 30 or len(after) < 30:
        return []
    radius = FADE_RADIUS_CELLS * cell
    own = cKDTree(before).query_ball_point(before, radius, return_length=True)
    other = cKDTree(after).query_ball_point(before, radius, return_length=True)
    both = (own >= 8) & (other > 0)
    usual = np.median(other[both] / own[both]) if both.any() else 0.0
    if usual <= 0:
        return []
    faded = (own >= 8) & (other > 0) & (other < FADE * usual * own)
    return _clusters(before[faded], cell)


def pair_noise(first: np.ndarray, second: np.ndarray) -> float:
    """How far apart two aligned reconstructions of the same surfaces typically are, across the
    surface: the distance from each point to the plane through its nearest point in the other cloud
    (normal from that point's 12 nearest neighbours, as in alignment.py), so the point spacing
    along the surface does not count. As a robust standard deviation: 1.4826 x the median, as for a
    normal distribution. Of the two directions the smaller one: where only one scan reached (a
    corner, the far half of a hall), its points are far from everything in the other one, and that
    is coverage, not noise."""
    if len(first) < 30 or len(second) < 30:
        return 0.0

    def across(points, reference):
        tree = cKDTree(reference)
        nearest = tree.query(points)[1]
        normals = _normals(reference, tree)
        return np.median(np.abs(np.einsum("ij,ij->i", points - reference[nearest], normals[nearest])))

    return 1.4826 * float(min(across(first, second), across(second, first)))


def _unmatched_index(points, errors, reference, reference_errors, cell_size) -> np.ndarray:
    """A mask over `points`: those farther from `reference` than the cell, 1.5 times the local
    point spacing, and ERROR_SIGMAS times the two points' combined error."""
    tree = cKDTree(reference)
    distances, nearest = tree.query(points)
    # Independently reconstructed surfaces have different point spacing. Estimate it
    # at each reference point using its fourth neighbour (the first hit is itself).
    spacing = tree.query(reference, k=[5])[0][:, 0]
    # Limit the influence of an isolated reference point in an otherwise dense scan.
    local_spacing = np.minimum(spacing[nearest], np.quantile(spacing, 0.95))
    combined = np.hypot(errors, reference_errors[nearest])
    tolerance = np.maximum(np.maximum(cell_size, 1.5 * local_spacing), ERROR_SIGMAS * combined)
    return distances > tolerance


def find_clusters(before: RoomModel, after: RoomModel, after_to_before: Alignment, *, shared_only: bool = True,
                  options: CompareOptions = CompareOptions(), metric: bool = False) -> Clusters:
    """candidate_clusters, with what else the matching and naming of the changes use. Each point
    has its error and tier.

    1. A point's error is its own (`point_errors`, scaled into the before frame for the after
       scan), but at least the pair's noise split over both scans (pair_noise / sqrt 2, measured
       on core points): independently reconstructed surfaces of the same room disagree by that
       much even where each scan thinks itself exact (the desk pair: 5-10 cm). Classic scans and
       older models have no errors and use the pair's noise alone; on clean scans it is far below
       the cell.
    2. Points beyond ERROR_SIGMAS combined errors (and the cell, as before) are unmatched.
    3. A cluster made mostly of gap fill (tier > 0) is reported, as uncertain (its share in
       `Clusters`): gap fill only exists where a scan's core saw nothing, so on its own it is weak
       evidence of an object. Gap fill's stated errors count GAP_ERROR_SCALE times.
    4. On the floor plan gap fill counts as seen with less weight (coverage.shared_area).
    5. The cell: 3% of the room's radius (reconstructions have arbitrary units), or for a pair in
       metres (`metric`) `metric_cell`, from the point spacing and the pair's noise.
    6. With `options.floor_plane`, unmatched points on the floor both scans saw are left out
       (planes.py).
    """
    first, second = point_info(before), point_info(after)
    before_points = first.points
    after_points = after_to_before.apply(second.points)
    after_own = second.errors * after_to_before.scale
    points = np.vstack((before_points, after_points))
    radius = np.quantile(np.linalg.norm(points - np.median(points, axis=0), axis=1), 0.9)
    cell_size = 0.03 * radius
    metre = metres(before_points, metric)

    noise = pair_noise(before_points[~first.gap], after_points[~second.gap])
    if metric:
        cell_size = metric_cell(before_points, after_points, noise, radius)
    floor = noise / np.sqrt(2)
    # Gap fill's stated errors are too small (GAP_ERROR_SCALE).
    before_own = np.where(first.gap, GAP_ERROR_SCALE * first.errors, first.errors)
    after_stated = np.where(second.gap, GAP_ERROR_SCALE * after_own, after_own)
    before_errors = np.fmax(before_own, floor)  # fmax: an unknown (NaN) error becomes the floor
    after_errors = np.fmax(after_stated, floor)

    room_floor = find_floor(before_points[~first.gap], after_points[~second.gap], cell_size, metre) if options.floor_plane else None

    def clusters(source, source_errors, source_gap, reference, reference_errors):
        mask = _unmatched_index(source, source_errors, reference, reference_errors, cell_size)
        if room_floor is not None:
            mask &= ~room_floor.contains(source)
        alone, gap = source[mask], source_gap[mask]
        return [(alone[group], float(gap[group].mean())) for group in _cluster_indices(alone, cell_size)]

    missing = clusters(before_points, before_errors, first.gap, after_points, after_errors)
    new = clusters(after_points, after_errors, second.gap, before_points, before_errors)
    faded = _faded(before_points, after_points, cell_size)
    if shared_only:
        area = shared_area(before_points, after_points, radius,
                           weights=(coverage_weights(first.errors, first.tiers, radius),
                                    coverage_weights(after_own, second.tiers, radius)))
        missing = [item for item in missing if area.keeps(item[0])]
        new = [item for item in new if area.keeps(item[0])]
        faded = [cluster for cluster in faded if area.keeps(cluster)]
    return Clusters([c for c, _ in missing], [c for c, _ in new], [g for _, g in missing], [g for _, g in new],
                    faded, metre, cell_size)


def find_candidates(before: RoomModel, after: RoomModel, after_to_before: Alignment,
                    options: CompareOptions = CompareOptions(), metric: bool = False) -> list[Change]:
    """Return provisional changes before attempting to pair moved objects."""
    missing, new = candidate_clusters(before, after, after_to_before, options=options, metric=metric)
    return [
        Change(kind=kind, position=tuple(points.mean(axis=0)))
        for kind, groups in (("missing", missing), ("new", new))
        for points in groups
    ]
