"""Align two independently reconstructed, Y-up room scans in before-scan coordinates.

Yaw, scale and shift by point-to-plane ICP in both directions (normals from the 12 nearest
samples): it does not slide slowly along walls as point-to-point ICP does, so it converges in
~10 rounds instead of ~100. Coarse to fine: 5 rounds from each of 16 yaw seeds, then only the 3
most promising run to convergence. On the four demo pairs: 0.8 s instead of 6-8 s, at the same or
better accuracy (benchmarks/alignment.py).

Metric pairs (`align(..., metric=True)`: both scans from the AR mode, in metres with +y up along
gravity) are aligned differently, see `fit_metric`: scale is 1, the yaw is searched over the whole
circle, and fit, scores and acceptance are in metres. Every other pair takes the path above.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy import fft
from scipy.spatial import cKDTree

from models import RoomModel

from .options import core_points


DEFAULT_MAX_ITERATIONS = 30
"""Rounds of point-to-plane ICP for the most promising starts (it converges in ~10-20)."""
YAW_SEEDS = 16
COARSE_ITERATIONS = 5
"""Rounds from every yaw seed before choosing which ones to refine."""
REFINED_SEEDS = 3
NORMAL_NEIGHBOURS = 12


class AlignmentError(ValueError):
    """The scans do not support a reliable alignment."""


@dataclass(frozen=True)
class Alignment:
    """For a column vector p from the after scan: p_before = scale * rotation @ p + translation."""

    scale: float
    rotation: np.ndarray
    translation: np.ndarray

    def apply(self, points: np.ndarray) -> np.ndarray:
        """Transform an array of XYZ rows into the before scan's frame."""
        return self.scale * (points @ self.rotation.T) + self.translation


def _sample(model: RoomModel):
    points = np.asarray(model.points, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise AlignmentError("Expected a cloud of finite XYZ points.")
    points = np.unique(points, axis=0)
    if len(points) < 30:
        raise AlignmentError("Too few distinct points to align the scan.")

    # Cap nearest-neighbour work for reconstructions with up to 100,000 points.
    if len(points) > 3000:
        indices = np.random.default_rng(0).choice(len(points), 3000, replace=False)
        points = points[indices]
    centre = np.median(points, axis=0)
    radius = np.quantile(np.linalg.norm(points - centre, axis=1), 0.9)
    if not np.isfinite(radius) or radius <= 0:
        raise AlignmentError("The scan has no usable spatial extent.")
    points = (points - centre) / radius
    if np.linalg.matrix_rank(points - points.mean(axis=0)) < 2:
        raise AlignmentError("The scan has too little spatial structure.")
    return points, centre, radius


def _rotation(yaw: float) -> np.ndarray:
    c, s = np.cos(yaw), np.sin(yaw)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _normals(points: np.ndarray, tree: cKDTree, k: int = NORMAL_NEIGHBOURS) -> np.ndarray:
    """Unit surface normals from the k nearest neighbours (smallest principal direction)."""
    neighbours = points[tree.query(points, k=k)[1]]
    centred = neighbours - neighbours.mean(axis=1, keepdims=True)
    return np.linalg.eigh(np.einsum("nki,nkj->nij", centred, centred))[1][:, :, 0]


def _plane_step(sources, targets, normals, pivot) -> tuple[float, float, np.ndarray]:
    """Small yaw, log-scale and shift that move `sources` onto the planes through `targets` with
    `normals`, linearised about `pivot`: minimises sum(n . (pivot + e^s R(yaw)(p - pivot) + t - q))^2."""
    arm = sources - pivot
    turn = np.column_stack((arm[:, 2], np.zeros(len(arm)), -arm[:, 0]))  # d/dyaw of R(yaw) @ arm at 0
    jacobian = np.column_stack((np.einsum("ij,ij->i", normals, turn), np.einsum("ij,ij->i", normals, arm), normals))
    residual = np.einsum("ij,ij->i", normals, targets - sources)
    solution = np.linalg.lstsq(jacobian, residual, rcond=None)[0]
    return float(solution[0]), float(solution[1]), solution[2:]


def _refine(source, target, source_tree, target_tree, source_normals, target_normals, yaw, max_iterations, start=None):
    """Point-to-plane ICP for yaw, scale and shift, in both directions, from `yaw` (or `start`)."""
    transform = start or Alignment(1.0, _rotation(yaw), np.zeros(3))
    for _ in range(max_iterations):
        placed = transform.apply(source)
        forward, target_index = target_tree.query(placed)
        # Query the reverse matches in the source frame so its tree can be reused.
        local = ((target - transform.translation) @ transform.rotation) / transform.scale
        backward, source_index = source_tree.query(local)
        # Trim each direction so an unseen corner or moved object does not pull the fit.
        keep_source = forward <= np.quantile(forward, 0.75)
        keep_target = backward <= np.quantile(backward, 0.75)
        # Source points onto target planes, and (the same residual seen from the target) the
        # matched source points onto their own planes, turned into the before frame.
        moving = np.vstack((placed[keep_source], placed[source_index[keep_target]]))
        fixed = np.vstack((target[target_index[keep_source]], target[keep_target]))
        normals = np.vstack((target_normals[target_index[keep_source]], source_normals[source_index[keep_target]] @ transform.rotation.T))
        pivot = moving.mean(axis=0)
        dyaw, dscale, shift = _plane_step(moving, fixed, normals, pivot)
        scale = transform.scale * np.exp(dscale)
        rotation = _rotation(dyaw) @ transform.rotation
        # p' = pivot + e^ds R(dyaw) (placed - pivot) + shift, folded into one similarity.
        translation = pivot + shift + np.exp(dscale) * (_rotation(dyaw) @ (transform.translation - pivot))
        updated = Alignment(float(scale), rotation, translation)
        # Both clouds already have unit radius. Reject fits that collapse one onto a small patch.
        if not 0.5 <= updated.scale <= 2.0:
            return None
        step = np.max(np.abs(updated.apply(source) - placed))
        transform = updated
        if step < 0.0001:
            break
    return transform


def _score(transform, source, target, target_tree, tolerance) -> tuple[float, float]:
    """The share of points within `tolerance` in the worse direction, and the symmetric loss."""
    placed = transform.apply(source)
    forward = target_tree.query(placed)[0]
    backward = cKDTree(placed).query(target)[0]
    overlap = min(np.mean(forward <= tolerance), np.mean(backward <= tolerance))
    # Give both scans equal weight even when one has many more points.
    loss = (np.minimum(forward, tolerance).mean() + np.minimum(backward, tolerance).mean()) / 2
    return overlap, loss


def align(before: RoomModel, after: RoomModel, *, max_iterations: int = DEFAULT_MAX_ITERATIONS,
          metric: bool = False) -> Alignment:
    """Estimate the after-to-before transform, or raise AlignmentError on a poor or ambiguous fit.

    Only core points (tier 0) take part: gap fill is where a scan saw too little to be sure, up to
    25 cm off, and the fit and its overlap score should rest on what both scans measured. Models
    without tiers are used whole.

    `metric`: the caller knows both models are in metres with +y up along gravity (both scans from
    the AR mode). Such pairs are aligned by `fit_metric`; the scan's own scale is kept (scale 1).
    `max_iterations` applies to the other path only."""
    if max_iterations < 1:
        raise ValueError("max_iterations must be positive.")
    before, after = core_points(before), core_points(after)
    if metric:
        fit = fit_metric(before, after)
        if fit.error:
            raise AlignmentError(fit.error)
        return fit.alignment
    target, centre_before, radius_before = _sample(before)
    source, centre_after, radius_after = _sample(after)
    target_tree, source_tree = cKDTree(target), cKDTree(source)
    # Distances here are fractions of the before scan's radius, not metres.
    tolerance = 0.075
    source_normals, target_normals = _normals(source, source_tree), _normals(target, target_tree)
    # Coarse to fine: a few rounds from every yaw seed, then only the most promising run to the end.
    coarse = []
    for yaw in np.linspace(-np.pi, np.pi, YAW_SEEDS, endpoint=False):
        transform = _refine(source, target, source_tree, target_tree, source_normals, target_normals, yaw, COARSE_ITERATIONS)
        if transform is not None:
            coarse.append((_score(transform, source, target, target_tree, tolerance)[1], transform))
    coarse.sort(key=lambda candidate: candidate[0])
    candidates = []
    for _, start in coarse[:REFINED_SEEDS]:
        transform = _refine(source, target, source_tree, target_tree, source_normals, target_normals, 0.0, max_iterations, start)
        if transform is None:
            continue
        overlap, loss = _score(transform, source, target, target_tree, tolerance)
        if overlap < 0.60:
            continue
        candidates.append((loss, transform))

    if not candidates:
        raise AlignmentError("Not enough shared structure to align the scans.")
    candidates.sort(key=lambda candidate: candidate[0])
    best_loss, best = candidates[0]
    for loss, other in candidates[1:]:
        if loss > best_loss * 1.05 + 0.0001:
            break
        # Similar residuals are fine if the yaw seeds converged to the same placement.
        difference = np.linalg.norm(best.apply(source) - other.apply(source), axis=1)
        if np.median(difference) > tolerance:
            raise AlignmentError("Multiple placements fit the scans equally well.")

    scale = best.scale * radius_before / radius_after
    translation = centre_before + radius_before * best.translation - scale * (best.rotation @ centre_after)
    return Alignment(float(scale), best.rotation, translation)


# --- Metric pairs ---------------------------------------------------------------------------------
# Two AR scans of the same room differ only by a turn about the vertical and a shift: both are in
# metres with +y along gravity. On the real pairs (changes/README.md, findings) the path above
# failed them in three ways, each fixed here:
# 1. Its tolerances are fractions of the room's radius: 1.37 m in a 20 x 30 m hall, where a wrong
#    placement scores more overlap than the right one. Here everything is in metres, scaled to the
#    noise measured between the two scans.
# 2. Its 16 yaw seeds never reached the hall's right placement. Here every yaw (2 degree steps) is
#    tried, each with its best shift from cross-correlating the two floor plans.
# 3. It accepted any placement above 0.60 overlap, the score of a wrong placement there. Here the
#    best placement must clearly beat the best different one, and the floors must line up.

METRIC_VOXEL = 0.05
"""Each scan is thinned to one point per cube of this size (metres)."""
METRIC_MAX_POINTS = 30000
"""At most this many points per scan after thinning (a random choice, fixed seed)."""
METRIC_QUICK_POINTS = 6000
"""After points used to refine every start; the chosen placement is then refined on all of them."""
METRIC_CELL = 0.15
"""Floor plan grid for the yaw search (metres)."""
METRIC_YAW_STEP = 2.0
"""Yaw search step (degrees); ICP takes it from there."""
METRIC_STARTS = 16
"""How many of the best yaws of the search (local maxima over the circle) ICP starts from."""
METRIC_BAND = (0.30, 0.20)
"""Scores use each scan's walls and furniture: points this far above its floor and below its top.
The floor matches at almost any placement, so it would only blur the scores."""
METRIC_MIN_TOLERANCE = 0.10
METRIC_MAX_TOLERANCE = 0.30
METRIC_NOISE_SIGMAS = 3.0
"""Two points match within NOISE_SIGMAS x the pair's measured noise, kept within the two limits
(metres): the desk pair (noise 3 cm) scores at 10 cm, the hall (15 cm) at 30 cm. Wider, wrong
placements score as well as the right one (finding 1)."""
NORMAL_AGREEMENT = float(np.cos(np.radians(25)))
"""Matched points must also face the same way (unsigned normals within 25 degrees): a wall that
lands across another one is not a match. This separates right from wrong placements far better
than distance alone (hall: 1.25 times the next placement's score by distance, 1.7 with normals)."""
METRIC_MARGIN = 1.5
"""The best placement must beat the best different placement by this much (`MetricFit.margin`:
the ratio of their odds of a point matching). Real AR pairs: right placements 1.6-10 (the hall
1.63, the hall with half of the after scan cut away 1.63, the desk pair and its halves 4.7-10);
wrong placements, between scans of different rooms, that pass the score and floor rules: at most
1.29 (two rooms with tables in rows). Wrong placements with a low score or floors apart reach
1.7, so no rule decides alone."""
METRIC_DISTINCT = 0.5
"""Two placements are different if they put the after scan's points a median of this far apart (metres)."""
METRIC_MIN_MATCHED = 200
"""Fewer matched wall and furniture points than this (each scan) is too little to decide on."""
METRIC_MIN_SCORE = 0.11
"""Below this score (share of wall and furniture points matched, mean of both scans) too little of
the scans is shared to decide: the hall's right placement scores 0.126; wrong placements that pass
the margin and floor rules at most 0.07."""
METRIC_FLOOR_GAP = 0.15
"""The best placement must put the two floors (2nd height percentile) within this distance
(metres): both scans stand on the same floor. Placements that do not are still competitors for
the margin: if one of them fits nearly as well, the shape alone does not decide."""
METRIC_ICP_ROUNDS = 30
METRIC_ICP_TRIM = 0.8
"""ICP fits the best 80% of matches each round: moved objects and parts only one scan saw."""


NO_SHARED_STRUCTURE = "Not enough shared structure to align the scans."
AMBIGUOUS = "Multiple placements fit the scans equally well."


@dataclass
class MetricFit:
    """What `fit_metric` found: the placement, how it was judged, and the reason if refused."""

    alignment: Alignment | None = None
    error: str = ""
    """Why the placement is not reliable, for the user ("" if it is)."""
    reason: str = ""
    """The rule that refused it, for benchmarks and tests: no start, too few wall points, floors
    apart, too little matches, no margin."""
    floor_gap: float = 0.0
    """How far apart (metres) the two floors are at the best placement."""
    tolerance: float = 0.0
    """Distance (metres) within which two points match: NOISE_SIGMAS x `noise`, within the limits."""
    noise: float = 0.0
    """Robust spread (metres) of the after scan's distances to the before scan's surfaces."""
    score: float = 0.0
    """Share of wall and furniture points that match (mean of both directions)."""
    runner_up: float = 0.0
    """The same for the best different placement (0 if every start found the same one)."""
    matched: tuple[int, int] = (0, 0)
    """Matched wall and furniture points: after in before, before in after."""
    starts: list = field(default_factory=list)
    """(yaw degrees, translation, score) of every refined start, best first, for diagnostics."""

    @property
    def margin(self) -> float:
        """How much better the best placement fits than the best different one: the ratio of
        their odds score / (1 - score). For low scores (little shared) this is about the ratio of
        the scores; for high ones it is about the ratio of the points left unmatched (a room
        that differs from its turned self only by one cabinet: 0.96 against 0.89 matched)."""
        if self.runner_up <= 0:
            return float("inf")
        odds = lambda score: score / max(1.0 - score, 1e-9)
        return odds(self.score) / odds(self.runner_up)


def _metric_points(model: RoomModel, rng: np.random.Generator) -> np.ndarray:
    points = np.asarray(model.points, dtype=float).reshape(-1, 3)
    points = points[np.isfinite(points).all(axis=1)]
    _, first = np.unique(np.floor(points / METRIC_VOXEL).astype(np.int64), axis=0, return_index=True)
    points = points[np.sort(first)]
    if len(points) > METRIC_MAX_POINTS:
        points = points[np.sort(rng.choice(len(points), METRIC_MAX_POINTS, replace=False))]
    if len(points) < 100:
        raise AlignmentError("Too few distinct points to align the scan.")
    return points


def _floor(points: np.ndarray) -> float:
    return float(np.percentile(points[:, 1], 2))


def _band(points: np.ndarray) -> np.ndarray:
    """Mask of the walls and furniture: METRIC_BAND above the floor and below the top."""
    low, high = _floor(points) + METRIC_BAND[0], np.percentile(points[:, 1], 99) - METRIC_BAND[1]
    return (points[:, 1] > low) & (points[:, 1] < high)


def _height_shift(before_y: np.ndarray, after_y: np.ndarray, step: float = 0.02) -> float:
    """dy with after_y + dy ~ before_y, from cross-correlating the two height histograms (floors,
    table tops and ceilings line up). Independent of the floors, so the floor check below means
    something."""
    low = min(before_y.min(), after_y.min()) - step
    edges = np.arange(low, max(before_y.max(), after_y.max()) + 2 * step, step)
    first = np.histogram(before_y, edges)[0].astype(float)
    second = np.histogram(after_y, edges)[0].astype(float)
    n = 2 * len(first)
    correlation = np.fft.irfft(np.fft.rfft(first, n) * np.conj(np.fft.rfft(second, n)), n)
    shift = int(np.argmax(correlation))
    return (shift - n if shift > n // 2 else shift) * step


def _floor_plan(xz: np.ndarray, origin: np.ndarray, size: int) -> np.ndarray:
    """Top-down image: log of the point count per cell, softened by one cell for the yaw steps."""
    index = np.floor((xz - origin) / METRIC_CELL).astype(int)
    inside = ((index >= 0) & (index < size)).all(axis=1)
    counts = np.bincount(index[inside, 0] * size + index[inside, 1], minlength=size * size)
    image = np.log1p(counts.reshape(size, size).astype(float))
    image = image + 0.5 * (np.roll(image, 1, 0) + np.roll(image, -1, 0))
    return image + 0.5 * (np.roll(image, 1, 1) + np.roll(image, -1, 1))


def _yaw_search(before_xz: np.ndarray, after_xz: np.ndarray) -> list[tuple[float, np.ndarray]]:
    """The METRIC_STARTS best (yaw, xz translation) by cross-correlating the floor plans of the
    walls and furniture at every yaw step (FFT: every shift at once), best first."""
    centre_before, centre_after = np.median(before_xz, axis=0), np.median(after_xz, axis=0)
    reach = max(np.percentile(np.linalg.norm(before_xz - centre_before, axis=1), 99.5),
                np.percentile(np.linalg.norm(after_xz - centre_after, axis=1), 99.5)) + 2 * METRIC_CELL
    size = int(np.ceil(2 * reach / METRIC_CELL)) + 1
    padded = fft.next_fast_len(2 * size, real=True)
    origin = centre_before - reach
    image = _floor_plan(before_xz, origin, size)
    spectrum = fft.rfft2(image, (padded, padded))
    norm = np.sqrt((image**2).sum())
    yaws = np.radians(np.arange(0.0, 360.0, METRIC_YAW_STEP))
    scores, shifts = np.zeros(len(yaws)), np.zeros((len(yaws), 2))
    for i, yaw in enumerate(yaws):
        turn = _rotation(yaw)[np.ix_([0, 2], [0, 2])]
        # The after scan turned about its centre and put on the before scan's: shift 0 there.
        other = _floor_plan((after_xz - centre_after) @ turn.T + centre_before, origin, size)
        correlation = fft.irfft2(spectrum * np.conj(fft.rfft2(other, (padded, padded))), (padded, padded))
        peak = np.unravel_index(int(np.argmax(correlation)), correlation.shape)
        scores[i] = correlation[peak] / (norm * np.sqrt((other**2).sum()) + 1e-12)
        offset = np.array([(k - padded if k > padded // 2 else k) * METRIC_CELL for k in peak])
        shifts[i] = centre_before + offset - turn @ centre_after
    # Local maxima over the circle of yaws, the highest first.
    peaks = np.flatnonzero((scores >= np.roll(scores, 1)) & (scores >= np.roll(scores, -1)))
    peaks = peaks[np.argsort(-scores[peaks], kind="stable")][:METRIC_STARTS]
    return [(float(yaws[i]), shifts[i]) for i in peaks]


def _metric_icp(source, target, target_tree, target_normals, yaw, translation, end_cap, rounds=METRIC_ICP_ROUNDS):
    """Point-to-plane ICP in metres with only yaw and shift free. Matches farther than a cap are not
    used: 50 cm at first (the yaw search's grid), down to `end_cap`. Returns (yaw, translation),
    or None if too few points match."""
    translation = np.asarray(translation, dtype=float).copy()
    for i in range(rounds):
        placed = source @ _rotation(yaw).T + translation
        cap = max(0.5 * (end_cap / 0.5) ** (i / 8), end_cap)
        distance, index = target_tree.query(placed, distance_upper_bound=cap)
        keep = np.flatnonzero(np.isfinite(distance))
        if len(keep) < 50:
            return None
        keep = keep[distance[keep] <= np.quantile(distance[keep], METRIC_ICP_TRIM)]
        normals = target_normals[index[keep]]
        residual = np.einsum("ij,ij->i", placed[keep] - target[index[keep]], normals)
        pivot = placed[keep].mean(axis=0)
        arm = placed[keep] - pivot
        turn = np.column_stack((arm[:, 2], np.zeros(len(arm)), -arm[:, 0]))  # d/dyaw of R(yaw) @ arm at 0
        jacobian = np.column_stack((np.einsum("ij,ij->i", turn, normals), normals))
        step = np.linalg.solve(jacobian.T @ jacobian + 1e-6 * np.eye(4), -jacobian.T @ residual)
        yaw += step[0]
        # p' = pivot + R(dyaw) (placed - pivot) + shift, folded into the translation.
        translation = pivot + _rotation(step[0]) @ (translation - pivot) + step[1:]
        if abs(step[0]) < 1e-5 and np.abs(step[1:]).max() < 1e-4 and i >= 8:
            break
    return float(yaw), translation


def _matched(before, before_normals, before_tree, after, after_normals, yaw, translation, tolerance) -> tuple[int, int]:
    """Points within `tolerance` of the other scan whose normals agree: after in before, before in after."""
    rotation = _rotation(yaw)
    placed, turned = after @ rotation.T + translation, after_normals @ rotation.T
    distance, index = before_tree.query(placed, distance_upper_bound=tolerance)
    near = np.flatnonzero(np.isfinite(distance))
    forward = np.count_nonzero(np.abs(np.einsum("ij,ij->i", turned[near], before_normals[index[near]])) > NORMAL_AGREEMENT)
    distance, index = cKDTree(placed).query(before, distance_upper_bound=tolerance)
    near = np.flatnonzero(np.isfinite(distance))
    backward = np.count_nonzero(np.abs(np.einsum("ij,ij->i", before_normals[near], turned[index[near]])) > NORMAL_AGREEMENT)
    return forward, backward


def _noise(before, before_tree, before_normals, after, yaw, translation) -> float:
    """1.4826 x the median distance of after points to the before scan's surfaces (those within
    50 cm), as candidates.pair_noise: a robust standard deviation of how far the scans disagree."""
    placed = after @ _rotation(yaw).T + translation
    distance, index = before_tree.query(placed, distance_upper_bound=0.5)
    near = np.isfinite(distance)
    if not near.any():
        return float("inf")
    across = np.einsum("ij,ij->i", placed[near] - before[index[near]], before_normals[index[near]])
    return 1.4826 * float(np.median(np.abs(across)))


def fit_metric(before: RoomModel, after: RoomModel) -> MetricFit:
    """Align two metric scans: yaw and shift, scale 1. Never raises for a poor fit: `error` says why
    it is not reliable (AlignmentError for unusable input).

    1. Thin both scans (METRIC_VOXEL). Normals from the 12 nearest points, as above. Height shift
       from the height histograms (`_height_shift`).
    2. Yaw search (`_yaw_search`) on the walls and furniture, the best METRIC_STARTS yaws.
    3. ICP (`_metric_icp`) from each, on a subsample of the after scan.
    4. Noise, from the start that matches the most points within METRIC_MIN_TOLERANCE; from it the
       tolerance; every start scored at it (`_matched`).
    5. Accept the best only if its floors line up (METRIC_FLOOR_GAP), it matches enough
       (METRIC_MIN_MATCHED, METRIC_MIN_SCORE) and it beats the best different placement by
       METRIC_MARGIN; then refine it on all points, matches capped at the tolerance.
    """
    rng = np.random.default_rng(0)
    target, source = _metric_points(before, rng), _metric_points(after, rng)
    target_tree, source_tree = cKDTree(target), cKDTree(source)
    target_normals, source_normals = _normals(target, target_tree), _normals(source, source_tree)
    target_band, source_band = _band(target), _band(source)
    walls_before, walls_after = target[target_band], source[source_band]
    if min(len(walls_before), len(walls_after)) < METRIC_MIN_MATCHED:
        return MetricFit(error=NO_SHARED_STRUCTURE, reason="too few wall points")
    walls_tree = cKDTree(walls_before)
    wall_normals_before, wall_normals_after = target_normals[target_band], source_normals[source_band]
    floor_before, floor_after = _floor(target), _floor(source)

    quick = source[np.sort(rng.choice(len(source), min(len(source), METRIC_QUICK_POINTS), replace=False))]
    height = _height_shift(target[:, 1], source[:, 1])
    starts = []
    for yaw, shift in _yaw_search(walls_before[:, [0, 2]], walls_after[:, [0, 2]]):
        refined = _metric_icp(quick, target, target_tree, target_normals, yaw, [shift[0], height, shift[1]], 0.15)
        if refined is not None:
            starts.append(refined)
    if not starts:
        return MetricFit(error=NO_SHARED_STRUCTURE, reason="no start")

    def score(start, tolerance):
        forward, backward = _matched(walls_before, wall_normals_before, walls_tree, walls_after, wall_normals_after, *start, tolerance)
        return (forward / len(walls_after) + backward / len(walls_before)) / 2, (forward, backward)

    provisional = max(starts, key=lambda start: score(start, METRIC_MIN_TOLERANCE)[0])
    noise = _noise(target, target_tree, target_normals, source, *provisional)
    tolerance = float(np.clip(METRIC_NOISE_SIGMAS * noise, METRIC_MIN_TOLERANCE, METRIC_MAX_TOLERANCE))
    scored = sorted(((*score(start, tolerance), start) for start in starts), key=lambda item: -item[0])
    best_score, matched, best = scored[0]
    placed = walls_after @ _rotation(best[0]).T + best[1]
    runner_up = 0.0
    for other_score, _, other in scored[1:]:
        if np.median(np.linalg.norm(walls_after @ _rotation(other[0]).T + other[1] - placed, axis=1)) > METRIC_DISTINCT:
            runner_up = other_score
            break
    fit = MetricFit(tolerance=tolerance, noise=noise, score=best_score, runner_up=runner_up, matched=matched,
                    floor_gap=abs(floor_after + best[1][1] - floor_before),
                    starts=[(float(np.degrees(s[0]) % 360), s[1], sc) for sc, _, s in scored])
    if fit.floor_gap > METRIC_FLOOR_GAP:
        fit.error, fit.reason = NO_SHARED_STRUCTURE, "floors apart"
    elif min(matched) < METRIC_MIN_MATCHED or best_score < METRIC_MIN_SCORE:
        fit.error, fit.reason = NO_SHARED_STRUCTURE, "too little matches"
    elif fit.margin < METRIC_MARGIN:
        fit.error, fit.reason = AMBIGUOUS, "no margin"
    if fit.error:
        return fit
    final = _metric_icp(source, target, target_tree, target_normals, *best, tolerance) or best
    yaw = float(np.angle(np.exp(1j * final[0])))
    fit.alignment = Alignment(1.0, _rotation(yaw), final[1])
    return fit
