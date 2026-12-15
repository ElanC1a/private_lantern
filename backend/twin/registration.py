"""Register the after scan onto the before scan: p_before = s · R(yaw) · p_after + t.

Both scans are upright (+y along gravity: COLMAP models are uprighted, WebXR is gravity-aligned),
so only a turn about the vertical, a shift and, for classic scans, a scale are unknown. That makes
an exhaustive global search cheap, with no feature descriptors (FPFH) needed:

1. Scale from the units (structure.py): exact for two AR scans, ±15% otherwise.
2. Height: the floors on top of each other.
3. Yaw and floor-plan shift: occupancy grids of the walls (weight 1) and the furniture (weight
   0.3) between knee and head height, cross-correlated (FFT) for every yaw in 2° steps and, for
   classic scans, scales within the units' uncertainty. Walls lead because furniture may have moved.
4. Refinement: point-to-plane ICP with only yaw, shift (and scale) free, first on the structure
   (walls and floor), then on everything with the worst 25% of matches left out.
5. Quality: fitness (share of after points within tolerance), inlier RMSE, the margin to the best
   clearly different placement (a symmetric room fits turned by 180°), a confidence and a status.
   `failed` means: do not report object movement from this registration.
"""

from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .geometry import yaw_rotation
from .schema import Registration

CELL_M = 0.10
BAND_M = (0.3, 2.0)
TOLERANCE_M = 0.08
YAW_STEP = 2.0
CANDIDATES = 6
SCALE_RANGE = (0.7, 1.4)
"""Allowed scale relative to the units' estimate (±15%), with room for a poor estimate."""


@dataclass
class RegistrationInput:
    """One scan, ready to register: thinned points, which of them are structure, normals, floor."""

    points: np.ndarray
    structure: np.ndarray
    normals: np.ndarray
    floor: float
    metre: float
    """One metre in this scan's units."""
    metric: bool


@dataclass
class _Pose:
    yaw: float
    scale: float
    t: np.ndarray

    def apply(self, points: np.ndarray) -> np.ndarray:
        return self.scale * points @ yaw_rotation(self.yaw).T + self.t


def register(before: RegistrationInput, after: RegistrationInput) -> Registration:
    metre = before.metre
    tolerance = TOLERANCE_M * metre
    fixed_scale = before.metric and after.metric
    scale0 = before.metre / after.metre
    scales = [scale0] if fixed_scale else list(scale0 * np.array([0.88, 0.94, 1.0, 1.06, 1.12]))

    tree = cKDTree(before.points)
    structure_tree = cKDTree(before.points[before.structure]) if before.structure.sum() > 50 else tree
    starts = _coarse(before, after, scales)
    results = []
    for yaw, scale, shift in starts:
        pose = _Pose(yaw, scale, np.array([shift[0], before.floor - scale * after.floor, shift[1]]))
        # Structure first (it does not move), then everything, trimmed.
        if after.structure.sum() > 50:
            pose = _icp(after.points[after.structure], before, pose, not fixed_scale, tolerance, trim=0.8)
        pose = _icp(after.points, before, pose, not fixed_scale, tolerance, trim=0.75)
        if not SCALE_RANGE[0] <= pose.scale / scale0 <= SCALE_RANGE[1]:
            continue  # ICP ran off (e.g. shrank the scan onto a corner): not a placement
        fitness, rmse = _fit(after.points, tree, pose, tolerance)
        # Both ways: a scan squeezed onto part of the other one fits well one way only.
        fitness = min(fitness, _fit_back(before.points, after.points, pose, tolerance))
        structure_fitness = _fit(after.points[after.structure], structure_tree, pose, tolerance)[0] if after.structure.sum() > 50 else fitness
        results.append((structure_fitness, fitness, rmse, pose))
    if not results:
        return _failed("every candidate placement ran off in scale")
    results.sort(key=lambda r: (-(r[0] + r[1]), r[2]))
    structure_fitness, fitness, rmse, best = results[0]

    margin = 1.0
    placed = best.apply(after.points)
    for other in results[1:]:
        if np.median(np.linalg.norm(other[3].apply(after.points) - placed, axis=1)) > 3 * tolerance:
            margin = (structure_fitness + fitness) / 2 - (other[0] + other[1]) / 2
            break
    confidence = float(np.clip(min(structure_fitness, fitness) / 0.6, 0, 1) * np.clip(margin / 0.1, 0, 1))
    status = "ok" if confidence >= 0.5 else "weak" if confidence >= 0.2 else "failed"
    rotation = yaw_rotation(best.yaw)
    matrix = np.eye(4)
    matrix[:3, :3] = best.scale * rotation
    matrix[:3, 3] = best.t
    return Registration(
        status=status, method="gravity-fft+icp", matrix=matrix.round(9).tolist(), scale=float(best.scale),
        yaw_degrees=float(np.degrees(np.angle(np.exp(1j * best.yaw)))), fitness=round(float(fitness), 4),
        inlier_rmse=float(rmse), confidence=round(confidence, 3),
        detail={"structure_fitness": round(float(structure_fitness), 4), "margin": round(float(margin), 4),
                "tolerance": float(tolerance), "scale_fixed": fixed_scale, "candidates": len(results)},
    )


def apply(registration: Registration, points: np.ndarray) -> np.ndarray:
    matrix = np.asarray(registration.matrix)
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def inverse(registration: Registration, points: np.ndarray) -> np.ndarray:
    matrix = np.asarray(registration.matrix)
    return (points - matrix[:3, 3]) @ np.linalg.inv(matrix[:3, :3]).T


def _band(scan: RegistrationInput, points: np.ndarray, floor: float, metre: float):
    low, high = floor + BAND_M[0] * metre, floor + BAND_M[1] * metre
    keep = (points[:, 1] > low) & (points[:, 1] < high)
    return keep


def _coarse(before: RegistrationInput, after: RegistrationInput, scales: list[float]):
    """(yaw, scale, xz shift) of the best few distinct floor-plan correlations."""
    metre = before.metre
    cell = CELL_M * metre
    keep_b = _band(before, before.points, before.floor, metre)
    plan_b = before.points[keep_b][:, [0, 2]]
    weight_b = np.where(before.structure[keep_b], 1.0, 0.3)
    keep_a = _band(after, after.points, after.floor, after.metre)
    plan_a = after.points[keep_a][:, [0, 2]]
    weight_a = np.where(after.structure[keep_a], 1.0, 0.3)

    origin_b = plan_b.min(axis=0) - 1.0 * metre
    size = int(np.ceil(np.max(np.ptp(plan_b, axis=0)) / cell + 2 * metre / cell)) * 2
    size = 1 << int(np.ceil(np.log2(size)))
    grid_b = _raster(plan_b - origin_b, weight_b, cell, size)
    spectrum_b = np.conj(np.fft.rfft2(grid_b))
    norm_b = np.linalg.norm(grid_b)

    scored = []
    for scale in scales:
        for yaw in np.radians(np.arange(0, 360, YAW_STEP)):
            c, s = np.cos(yaw), np.sin(yaw)
            # The plan part of yaw_rotation: x' = c x + s z, z' = -s x + c z.
            turned = scale * np.column_stack((c * plan_a[:, 0] + s * plan_a[:, 1], -s * plan_a[:, 0] + c * plan_a[:, 1]))
            origin_a = turned.min(axis=0)
            grid_a = _raster(turned - origin_a, weight_a, cell, size)
            correlation = np.fft.irfft2(np.fft.rfft2(grid_a) * spectrum_b, s=grid_b.shape)
            # correlation[k] = Σ a[x + k] b[x]: cell x + k of a lies on cell x of b, so a moves by -k cells.
            peak = np.unravel_index(np.argmax(correlation), correlation.shape)
            score = correlation[peak] / (norm_b * np.linalg.norm(grid_a) + 1e-12)
            k = np.array([peak[0] if peak[0] < size // 2 else peak[0] - size, peak[1] if peak[1] < size // 2 else peak[1] - size])
            shift = origin_b - origin_a - k * cell
            scored.append((score, yaw, scale, shift))
    scored.sort(key=lambda r: -r[0])
    chosen = []
    for score, yaw, scale, shift in scored:
        if all(abs(np.angle(np.exp(1j * (yaw - y)))) > np.radians(10) or np.linalg.norm(shift - sh) > 0.5 * metre for _, y, _, sh in chosen):
            chosen.append((score, yaw, scale, shift))
        if len(chosen) == CANDIDATES:
            break
    return [(yaw, scale, shift) for _, yaw, scale, shift in chosen]


def _raster(points: np.ndarray, weights: np.ndarray, cell: float, size: int) -> np.ndarray:
    grid = np.zeros((size, size))
    index = np.floor(points / cell).astype(int)
    ok = np.all((index >= 0) & (index < size), axis=1)
    np.add.at(grid, (index[ok, 0], index[ok, 1]), weights[ok])
    return np.sqrt(grid)  # dense walls should not drown everything else


def _icp(source: np.ndarray, target: RegistrationInput, pose: _Pose, with_scale: bool, tolerance: float, trim: float, iterations: int = 40) -> _Pose:
    """Gauss-Newton on point-to-plane distances, yaw/shift(/scale) only. The scale acts about the
    source's centroid (not its far-away origin, where scale and shift would trade off), and each
    step is limited, so a poor match cannot throw the pose away."""
    tree = cKDTree(target.points)
    centre = source.mean(axis=0)
    local = source - centre
    yaw, scale = pose.yaw, pose.scale
    t = pose.apply(centre[None])[0]  # where the centroid lands: q = scale · R · local + t
    for _ in range(iterations):
        rotated = local @ yaw_rotation(yaw).T
        placed = scale * rotated + t
        distance, nearest = tree.query(placed, distance_upper_bound=6 * tolerance)
        ok = np.isfinite(distance)
        if ok.sum() < 20:
            break
        keep = np.flatnonzero(ok)
        keep = keep[distance[keep] <= np.quantile(distance[keep], trim)]
        q, n = placed[keep], target.normals[nearest[keep]]
        r = np.einsum("ij,ij->i", n, q - target.points[nearest[keep]])
        sr = scale * rotated[keep]
        d_yaw = np.column_stack((sr[:, 2], np.zeros(len(keep)), -sr[:, 0]))
        columns = [np.einsum("ij,ij->i", n, d_yaw), n[:, 0], n[:, 1], n[:, 2]]
        if with_scale:
            columns.append(np.einsum("ij,ij->i", n, sr))
        step, *_ = np.linalg.lstsq(np.column_stack(columns), -r, rcond=None)
        step[0] = np.clip(step[0], -0.05, 0.05)
        yaw += step[0]
        t = t + step[1:4]
        if with_scale:
            scale *= np.exp(np.clip(step[4], -0.03, 0.03))
        if abs(step[0]) < 1e-5 and np.linalg.norm(step[1:4]) < 1e-3 * tolerance and (not with_scale or abs(step[4]) < 1e-5):
            break
    return _Pose(yaw, scale, t - scale * yaw_rotation(yaw) @ centre)


def _fit(points: np.ndarray, tree: cKDTree, pose: _Pose, tolerance: float) -> tuple[float, float]:
    distance = tree.query(pose.apply(points))[0]
    inliers = distance < tolerance
    rmse = float(np.sqrt(np.mean(distance[inliers] ** 2))) if inliers.any() else float("inf")
    return float(inliers.mean()), rmse


def _fit_back(before_points: np.ndarray, after_points: np.ndarray, pose: _Pose, tolerance: float) -> float:
    """Share of the before points with a placed after point within tolerance."""
    return float((cKDTree(pose.apply(after_points)).query(before_points)[0] < tolerance).mean())


def _failed(reason: str) -> Registration:
    return Registration(status="failed", method="gravity-fft+icp", matrix=np.eye(4).tolist(), scale=1.0, yaw_degrees=0.0,
                        fitness=0.0, inlier_rmse=float("inf"), confidence=0.0, detail={"reason": reason})
