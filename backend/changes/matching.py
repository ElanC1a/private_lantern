"""Match missing and new clusters by their geometry in the aligned room."""

from collections import Counter
from dataclasses import dataclass, field

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from models import Change

_SPREAD_TOLERANCE = 0.20  # Fraction of the smaller cluster's RMS radius.
_YAW_ROTATIONS = Rotation.from_euler("y", np.arange(0, 360, 15).reshape(-1, 1), degrees=True).as_matrix()


MAX_PARTIAL_MOVE = 2.0
"""Metres. A move found from a fragment or a ghost (`_partial_matches`) is at most this
long: that evidence is weaker than a whole shape, and look-alike objects further apart stay gone +
new (twin/README.md, known limits)."""
MIN_PARTIAL_RADIUS = 0.25
"""Metres (RMS radius of the larger cluster, about 0.25 for a chair, 0.2 for a 40 cm crate): small
objects are too generic for a fragment to tell which one it is (in the cluttered desk room, crates
were paired with pieces of other things)."""
_CONTAINED = 0.8
"""Share of a fragment's points that must lie on the whole object."""
_FRAGMENT_SIZE = 0.4
_FRAGMENT_SHARE = 0.25
"""A fragment's RMS radius is at least _FRAGMENT_SIZE of the whole's, and it has at least
_FRAGMENT_SHARE as many points: a small blob fits anywhere (on the demo lecture hall, a patch
beside a new stack of crates, with 16% of its points, which the crates now hide)."""
_DENSITY_RATIO = 1.7
"""A fragment and the whole are sampled alike: their typical point spacings differ by less than
this factor (a smaller copy of the same shape, sampled with as many points, is denser)."""


class _Shape:
    def __init__(self, points: np.ndarray):
        self.count = len(points)
        self.centre = points.mean(axis=0)
        centred = points - points.mean(axis=0)
        # Horizontal principal spreads and vertical spread keep their values under yaw.
        horizontal = centred[:, [0, 2]]
        variances = np.linalg.eigvalsh(horizontal.T @ horizontal / len(points))
        self.spreads = np.r_[np.sqrt(np.maximum(variances, 0)), points[:, 1].std()]
        self.radius = np.linalg.norm(self.spreads)
        if len(points) > 256:
            indices = np.random.default_rng(0).choice(len(points), 256, replace=False)
            centred = centred[indices]
        self.points = centred
        self.tree = cKDTree(centred)

    @property
    def spacing(self) -> float:
        """Median distance to the nearest other point, of the whole cluster (not the sample)."""
        if not hasattr(self, "_spacing"):
            self._spacing = float(np.median(self.tree.query(self.points, k=[2])[0][:, 0])) * np.sqrt(
                len(self.points) / max(self.count, 1)) if len(self.points) > 1 else 0.0
        return self._spacing


@dataclass
class MatchTrace:
    """Benchmark diagnostics. Indices refer to the input missing and new cluster lists."""

    sources: list[tuple[int | None, int | None]] = field(default_factory=list)
    tested: dict[tuple[int, int], str] = field(default_factory=dict)
    faded: dict[int, int] = field(default_factory=dict)
    """Change index -> index of the faded place that is its old end (`_partial_matches`)."""


def _shape_rejection(first: _Shape, second: _Shape) -> str | None:
    radius = min(first.radius, second.radius)
    if np.max(np.abs(first.spreads - second.spreads)) > _SPREAD_TOLERANCE * radius:
        return "spread"
    # No rescaling: a larger object of the same shape is a different candidate.
    # Require four fifths of each sample to agree at the same orientation.
    tolerance = 0.35 * radius
    for rotation in _YAW_ROTATIONS:
        forward = second.tree.query(first.points @ rotation.T, distance_upper_bound=tolerance)[0]
        if np.isfinite(forward).mean() >= 0.8:
            reverse = first.tree.query(second.points @ rotation, distance_upper_bound=tolerance)[0]
            if np.isfinite(reverse).mean() >= 0.8:
                return None
    return "shape"


def _unique_matches(missing: list[np.ndarray], new: list[np.ndarray], trace: MatchTrace | None,
                    ambiguous: tuple[set, set] | None = None) -> dict[int, int]:
    """`ambiguous`, if given, receives the missing and new clusters with a match that is not unique."""
    if not missing or not new:
        return {}
    added = [_Shape(points) for points in new]
    size_index = cKDTree([shape.spreads for shape in added])
    possible = {}
    tested = {}
    claims = Counter()
    for i, points in enumerate(missing):
        shape = _Shape(points)
        nearby_sizes = size_index.query_ball_point(shape.spreads, _SPREAD_TOLERANCE * shape.radius, p=np.inf)
        matches = []
        for j in nearby_sizes:
            rejection = _shape_rejection(shape, added[j])
            tested[i, j] = rejection
            if rejection is None:
                matches.append(j)
            if trace is not None:
                trace.tested[i, j] = rejection or "ambiguous"
        claims.update(matches)
        if len(matches) == 1:
            possible[i] = matches[0]
    pairs = {i: j for i, j in possible.items() if claims[j] == 1}
    if ambiguous is not None:
        for (i, j), decision in tested.items():
            if decision is None and pairs.get(i) != j:
                ambiguous[0].add(i)
                ambiguous[1].add(j)
    if trace is not None:
        for i, j in pairs.items():
            trace.tested[i, j] = "paired"
    return pairs


def _fragment_of(part: _Shape, whole: _Shape) -> bool:
    """Does `part` lie on `whole` (turned about the vertical, shifted, not scaled)? For one of a
    move's two clusters that the scans saw only in part, or that a ghost left behind cut into."""
    tolerance = _SPREAD_TOLERANCE * whole.radius
    if part.radius < _FRAGMENT_SIZE * whole.radius or part.count < _FRAGMENT_SHARE * whole.count:
        return False
    if part.spreads[2] < _FRAGMENT_SIZE * whole.spreads[2]:
        return False  # flat: the floor or a table top that a new object now hides, not a part of it
    if np.any(part.spreads > whole.spreads + tolerance):
        return False
    if not 1 / _DENSITY_RATIO < part.spacing / max(whole.spacing, 1e-12) < _DENSITY_RATIO:
        return False
    tolerance = 0.35 * part.radius
    for rotation in _YAW_ROTATIONS:
        turned = part.points @ rotation.T
        shift = np.zeros(3)
        for _ in range(8):  # the part's place on the whole: shift only, nearest points (ICP)
            distances, nearest = whole.tree.query(turned + shift)
            close = distances <= 2 * tolerance
            if close.sum() < 3:
                break
            step = (whole.points[nearest[close]] - (turned + shift)[close]).mean(axis=0)
            shift += step
            if np.linalg.norm(step) < 0.01 * tolerance:
                break
        if np.mean(whole.tree.query(turned + shift)[0] <= tolerance) >= _CONTAINED:
            return True
    return False


def _partial_pair(first: _Shape, second: _Shape) -> bool:
    """One of the two is a fragment of the other (in either direction)."""
    small, large = (first, second) if first.radius <= second.radius else (second, first)
    return _fragment_of(small, large)


def _unique(candidates: dict[int, list[int]]) -> dict[int, int]:
    """The pairs i -> j where i has exactly one candidate j and no other i has j."""
    claims = Counter(j for options in candidates.values() for j in options)
    return {i: options[0] for i, options in candidates.items() if len(options) == 1 and claims[options[0]] == 1}


def _partial_matches(missing, new, faded, pairs, ambiguous, max_move, min_radius, trace) -> tuple[dict[int, int], dict[int, int]]:
    """Moves from what the exact pairing left: a missing and a new cluster of which one is a
    fragment of the other, then a new cluster and a faded place (a ghost of the same shape, or of
    a part of it). Clusters that the exact test found ambiguous stay unpaired. Both steps only
    within `max_move`, for objects of at least `min_radius` (RMS), and only unique pairs: a
    cluster that could also be a fragment of, or contain, any other cluster (paired or not) is
    left as it is. Returns {missing i: new j}, {faded f: new j}."""
    shapes_missing = [_Shape(points) for points in missing]
    shapes_new = [_Shape(points) for points in new]

    def near(a: _Shape, b: _Shape) -> bool:
        return np.linalg.norm(a.centre - b.centre) <= max_move and max(a.radius, b.radius) >= min_radius

    # Every plausible counterpart, among all clusters: an exact pair counts as one.
    candidates = {i: [j for j, other in enumerate(shapes_new)
                      if pairs.get(i) == j or (near(shape, other) and _partial_pair(shape, other))]
                  for i, shape in enumerate(shapes_missing)}
    claims = Counter(j for options in candidates.values() for j in options)
    taken = set(pairs) | ambiguous[0], set(pairs.values()) | ambiguous[1]
    partial = {i: options[0] for i, options in candidates.items()
               if i not in taken[0] and len(options) == 1 and options[0] not in taken[1] and claims[options[0]] == 1}
    if trace is not None:
        for i, options in candidates.items():
            for j in options:
                if pairs.get(i) != j:
                    trace.tested[i, j] = "partial" if partial.get(i) == j else "ambiguous partial"
    free_new = [j for j in range(len(new)) if j not in taken[1]]
    shapes_new = {j: shapes_new[j] for j in free_new}

    left = {j: shape for j, shape in shapes_new.items() if j not in partial.values()}
    ghosts = {}
    for f, points in enumerate(faded):
        shape = _Shape(points)
        ghosts[f] = [j for j, other in left.items() if near(shape, other) and _ghost_of(shape, other)]
    return partial, _unique(ghosts)


def _ghost_of(faded: _Shape, arrived: _Shape) -> bool:
    """Is the faded place where `arrived` stood before? The faded place holds the whole object in
    the before scan (the after scan only thinned it), perhaps with a rim of what stood around it
    (the floor next to it lost neighbours too): the arrived object must lie on it as a whole
    (_fragment_of in that direction only), with a similar number of points (within
    _DENSITY_RATIO squared), and the two must not overlap."""
    if np.linalg.norm(faded.centre - arrived.centre) <= arrived.radius:
        return False
    if not 1 / _DENSITY_RATIO**2 < faded.count / max(arrived.count, 1) < _DENSITY_RATIO**2:
        return False
    return _shape_rejection(faded, arrived) is None or _fragment_of(arrived, faded)


def _overlaps(cluster: np.ndarray, region: np.ndarray, distance: float) -> bool:
    """Most of `cluster` lies within `distance` of `region`."""
    return np.mean(cKDTree(region).query(cluster)[0] <= distance) >= 0.5


def match_moves(missing: list[np.ndarray], new: list[np.ndarray], *, trace: MatchTrace | None = None,
                faded: list[np.ndarray] = (), metre: float = 1.0, cell: float = 0.0) -> list[Change]:
    """Emit a move only when each cluster has exactly one plausible counterpart.

    Clusters left unpaired are paired once more, by fragment and by
    `faded` places (candidates.Clusters.faded), up to MAX_PARTIAL_MOVE metres (`metre`: one metre
    in the clusters' units). A missing cluster within a `cell` of a faded place used by a move is
    part of that move. Order: missing clusters as moved or missing, then moves from a faded place,
    then the new clusters left; `trace.sources` lists each change's clusters in that order (None
    for a faded place's old end, its index in `trace.faded`)."""
    if trace is not None:
        trace.sources.clear()
        trace.tested.clear()
        trace.faded.clear()
    ambiguous = (set(), set())
    pairs = _unique_matches(missing, new, trace, ambiguous)
    partial, ghost_moves = _partial_matches(missing, new, faded, pairs, ambiguous, MAX_PARTIAL_MOVE * metre,
                                            MIN_PARTIAL_RADIUS * metre, trace)
    pairs = {**pairs, **partial}
    used = [faded[f] for f in ghost_moves]
    paired_new = set(pairs.values()) | set(ghost_moves.values())
    changes = []
    for i, points in enumerate(missing):
        if i not in pairs and any(_overlaps(points, region, max(cell, 1e-12) * 2) for region in used):
            continue  # a fragment of the old place of a move from a faded place
        if trace is not None:
            trace.sources.append((i, pairs.get(i)))
        previous = tuple(points.mean(axis=0))
        if i in pairs:
            position = tuple(new[pairs[i]].mean(axis=0))
            changes.append(Change(kind="moved", previous_position=previous, position=position))
        else:
            changes.append(Change(kind="missing", position=previous))
    for f, j in ghost_moves.items():
        if trace is not None:
            trace.faded[len(trace.sources)] = f
            trace.sources.append((None, j))
        changes.append(Change(kind="moved", previous_position=tuple(faded[f].mean(axis=0)), position=tuple(new[j].mean(axis=0))))
    for j, points in enumerate(new):
        if j not in paired_new:
            if trace is not None:
                trace.sources.append((None, j))
            changes.append(Change(kind="new", position=tuple(points.mean(axis=0))))
    return changes
