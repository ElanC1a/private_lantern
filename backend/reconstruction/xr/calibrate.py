"""The phone's depth checked against the triangulated (SIFT) points, and its distance-dependent bias
taken out before fusion.

Phone depth (ARCore depth from motion) is not only noisy, it is off by a few percent in a way that
depends on the distance and differs from scan to scan. Real scans against their own triangulated
points (median of SIFT z / phone depth, smooth parts of the depth map only):

| scan                 | 1-1.5 m | 1.5-2 m | 2-2.5 m | 2.5-3 m | 3-3.5 m |
|----------------------|---------|---------|---------|---------|---------|
| desk 3d2ce85f        |  0.99   |  1.00   |  1.00   |  1.01   |  1.02   |
| seminar room aa159e03|  1.02   |  1.02   |  1.03   |  1.04   |  1.06   |
| office ba9b73b8      |  0.93   |  0.94   |  0.97   |  1.00   |  1.00   |

The classic pipeline's model of the same keyframes (no WebXR poses, no phone depth; placed by its
cameras, 0.1-0.5 cm RMS) gives the same ratios on the desk scans, so it is the depth, not the
triangulation. Averaging frames does not remove such a bias: a wall seen only from 3 m lands
centimetres off.

`fit` measures the ratio per band of measured depth from every observation of a well-tracked
point in a frame with depth, where the depth map is smooth around it, and `DepthCalibration.apply`
scales each depth value by the ratio interpolated at its depth (held constant beyond the outermost
bands). Bands with too few observations, too few frames, or too much spread are left out.

A bias that is real but small, or ratios that the triangulated points get wrong themselves, can make
the depth worse: on two of eight real scans (the stuz2 halls) it put more points below the
floor. So `calibrate` applies it only when it predicts the depth better at points it was not fitted
on (`heldout`): the points are split in two halves, the ratios fitted on one and checked on the
other, both ways. Unless that lowers the error by `CalibrationOptions.min_improvement`, the depth is
fused as the phone measured it.
"""

from dataclasses import dataclass, replace

import numpy as np
import pycolmap

from .depth import DepthFrame

EDGES = (0.3, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 8.0)
"""Bands of measured depth (metres) the ratio is measured in."""


@dataclass(frozen=True)
class CalibrationOptions:
    min_track_length: int = 3
    max_reprojection_error: float = 2.0
    max_roughness: float = 0.05
    """Leave out observations where the depth map's 3 x 3 pixels around them span more than this
    share of the depth: the phone smooths depth across edges, so there it is not the point's."""
    min_observations: int = 50
    min_frames: int = 8
    max_spread: float = 0.15
    """Largest interquartile range of the ratio in a band."""
    max_correction: float = 0.2
    """Ratios are clipped to 1 -/+ this."""
    tolerance: float = 0.01
    """Ratios are moved this much towards 1 (within it: 1, no change): the triangulated points
    have systematic errors of their own. On the simulated demo rooms with unbiased depth the
    measured ratios were 0.993-1.010, and correcting by them made the fused points 0.1-0.6 cm
    worse (median); with this tolerance they are unchanged."""
    min_improvement: float = 0.05
    """Share by which the calibration must lower the held-out error (`heldout`) to be applied. The
    error of one observation is mostly random (fusion averages that out), so a few percent less is a
    large part of the systematic error. Simulated demo rooms: unbiased depth 0.0% (all ratios within
    the tolerance), phone-like bias 6.3-27.6%; other random halves (seed) move it by under 1 point.
    Real scans: office 25%, seminar room 13% (applied); stuz2 3-5% and 1%, where the calibration
    put more points below the floor; desks 0-3%."""
    min_heldout: int = 500
    """Fewest held-out observations in each half for `heldout` to judge the calibration (HG E5: 940
    in all, not judged)."""
    seed: int = 0
    """Of the split into halves."""


@dataclass(frozen=True)
class DepthCalibration:
    depth: np.ndarray
    """Median measured depth of each band used (metres), increasing."""
    ratio: np.ndarray
    """True / measured depth there."""
    observations: int
    heldout: tuple[float, float] | None = None
    """Held-out error before and after (`heldout`); None with too few observations."""
    applied: bool = False

    def apply(self, depth: np.ndarray) -> np.ndarray:
        if not len(self.depth):
            return depth
        out = depth.copy()
        known = depth > 0
        out[known] = depth[known] * np.interp(depth[known], self.depth, self.ratio).astype(depth.dtype)
        return out

    def report(self) -> dict:
        before, after = self.heldout or (None, None)
        return {"applied": self.applied, "observations": self.observations,
                "heldout_before": None if before is None else round(before, 4),
                "heldout_after": None if after is None else round(after, 4),
                "bands": [[round(float(d), 2), round(float(r), 3)] for d, r in zip(self.depth, self.ratio)]}


def observations(model: pycolmap.Reconstruction, frames: list[DepthFrame], options: CalibrationOptions = CalibrationOptions()) -> np.ndarray:
    """(frame index, measured depth, triangulated depth, point id) for every observation of a good
    point in a frame with depth (`CalibrationOptions`), N x 4."""
    by_name = {f.frame.name: i for i, f in enumerate(frames)}
    rows = []
    for image in model.images.values():
        i = by_name.get(image.name)
        if i is None or not image.has_pose:
            continue
        ids = [p.point3D_id for p in image.points2D if p.has_point3D()]
        ids = [pid for pid in ids if model.points3D[pid].track.length() >= options.min_track_length
               and model.points3D[pid].error <= options.max_reprojection_error]
        if not ids:
            continue
        xyz = np.array([model.points3D[pid].xyz for pid in ids])
        rows.append(_sample(frames[i], xyz, i, options.max_roughness, np.array(ids, np.float64)))
    return np.concatenate(rows) if rows else np.zeros((0, 4))


def _sample(frame: DepthFrame, xyz: np.ndarray, index: int, max_roughness: float, ids: np.ndarray | None = None) -> np.ndarray:
    f = frame.frame
    rotation, centre = frame.world_from_camera[:, :3], frame.world_from_camera[:, 3]
    local = (xyz - centre) @ rotation
    z = local[:, 2]
    ids = np.full(len(xyz), -1.0) if ids is None else ids
    front = z > 0.1
    local, z, ids = local[front], z[front], ids[front]
    u = f.focal[0] * local[:, 0] / z + f.principal_point[0]
    v = f.focal[1] * local[:, 1] / z + f.principal_point[1]
    dh, dw = frame.depth.shape
    x, y = np.floor(u * dw / f.width).astype(int), np.floor(v * dh / f.height).astype(int)
    inside = (x >= 0) & (y >= 0) & (x < dw) & (y < dh)
    x, y, z, ids = x[inside], y[inside], z[inside], ids[inside]
    padded = np.pad(frame.depth.astype(np.float64), 1)
    window = np.stack([padded[y + 1 + dy, x + 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)], axis=1)
    measured = window[:, 4]
    known = window > 0
    spread = np.where(known, window, 0).max(axis=1) - np.where(known, window, np.inf).min(axis=1)
    ok = (measured > 0) & (spread <= max_roughness * np.maximum(measured, 0.3))
    return np.stack([np.full(ok.sum(), index, np.float64), measured[ok], z[ok], ids[ok]], axis=1)


def fit(rows: np.ndarray, options: CalibrationOptions = CalibrationOptions()) -> DepthCalibration:
    """The ratio true / measured depth per band of measured depth (`observations`)."""
    depth, ratio = [], []
    for lo, hi in zip(EDGES[:-1], EDGES[1:]):
        band = rows[(rows[:, 1] >= lo) & (rows[:, 1] < hi)]
        if len(band) < options.min_observations or len(np.unique(band[:, 0])) < options.min_frames:
            continue
        r = band[:, 2] / band[:, 1]
        q1, q3 = np.percentile(r, [25, 75])
        if q3 - q1 > options.max_spread:
            continue
        depth.append(float(np.median(band[:, 1])))
        off = float(np.median(r)) - 1
        off = np.sign(off) * min(max(abs(off) - options.tolerance, 0.0), options.max_correction)
        ratio.append(1 + float(off))
    return DepthCalibration(np.array(depth), np.array(ratio), len(rows))


def heldout(rows: np.ndarray, options: CalibrationOptions = CalibrationOptions()) -> tuple[float, float] | None:
    """Median relative error |measured - triangulated| / triangulated depth of observations the
    calibration was not fitted on, before and after it: the points (not the observations, a point's
    observations all go to the same half) split into two random halves (`CalibrationOptions.seed`),
    ratios fitted on one half's observations (`fit`) and checked on the other's, both ways,
    averaged. None if a half has fewer than `CalibrationOptions.min_heldout` observations."""
    points = np.unique(rows[:, 3])
    first = np.isin(rows[:, 3], np.random.default_rng(options.seed).permutation(points)[: len(points) // 2])
    before, after = [], []
    for train, test in ((first, ~first), (~first, first)):
        if test.sum() < options.min_heldout:
            return None
        measured, true = rows[test, 1], rows[test, 2]
        before.append(np.median(np.abs(measured - true) / true))
        after.append(np.median(np.abs(fit(rows[train], options).apply(measured) - true) / true))
    return float(np.mean(before)), float(np.mean(after))


def calibrate(model: pycolmap.Reconstruction, frames: list[DepthFrame],
              options: CalibrationOptions = CalibrationOptions()) -> tuple[list[DepthFrame], DepthCalibration]:
    """The frames with their depth calibrated against the model's points if that predicts the depth
    better at held-out points (`heldout`), else the frames as they were; and the calibration."""
    rows = observations(model, frames, options)
    calibration = fit(rows, options)
    check = heldout(rows, options)
    applied = (check is not None and check[1] <= (1 - options.min_improvement) * check[0]
               and len(calibration.depth) > 0 and not np.all(calibration.ratio == 1))
    calibration = replace(calibration, heldout=check, applied=applied)
    if not applied:
        return frames, calibration
    return [DepthFrame(f.frame, f.world_from_camera, calibration.apply(f.depth), f.image) for f in frames], calibration
