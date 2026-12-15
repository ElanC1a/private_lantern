"""What a phone's WebXR tracking would have reported along a known camera path, for tests and the
evaluation (no phone needed).

ARCore-style visual-inertial tracking is good but not perfect. `track` adds, on top of the true
path (all configurable in `TrackingError`):

- jitter: a few millimetres and a tenth of a degree per frame,
- drift: the position wanders off by about 1% of the distance walked, mostly sideways (gravity
  keeps height and tilt honest), and the heading turns slowly (yaw drift, degrees per metre),
- scale: the whole path a little too long or short (VIO scale error),
- lens: the focal length the phone reports a little off (factory calibration, cropping).

`sensor_depth` turns true depth into what the `depth-sensing` feature hands out: low resolution,
smoothed across edges, noise growing with distance, holes and some outliers.
"""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class TrackingError:
    jitter_m: float = 0.003
    jitter_deg: float = 0.1
    drift: float = 0.01
    """Position drift per metre walked (0.01 = 1 cm per metre)."""
    yaw_drift_deg_per_m: float = 0.3
    scale: float = 0.005
    """Relative scale error of the whole path."""
    focal: float = 0.01
    """Relative error of the reported focal length."""
    seed: int = 0


@dataclass(frozen=True)
class DepthError:
    width: int = 160
    """Depth map width; the height follows the image's aspect (ARCore: 160 x 90 to 256 x 192)."""
    linear: float = 0.01
    """Noise standard deviation per metre of depth..."""
    quadratic: float = 0.005
    """...plus this per metre squared (stereo-from-motion depth gets worse with distance fast)."""
    holes: float = 0.08
    """Share of pixels without a value."""
    outliers: float = 0.01
    """Share of pixels with a wrong value (anywhere between 0.3 m and the true depth)."""
    max_range: float = 8.0
    frame_scale: float = 0.0
    """Standard deviation of a whole frame's depth scale error (relative). Depth from motion gets
    each frame's scale from a short baseline, and real scans disagree with their own triangulated
    SIFT points by a per-frame factor: 10th to 90th percentile -1.3% to +1.9% (desk 3d2ce85f),
    -6.1% to +3.6% (seminar room aa159e03). `PHONE_DEPTH` uses 0.025."""
    far_bias: float = 0.0
    """Relative error per metre of depth beyond 1.5 m, negative = too short: measured = true x
    (1 + far_bias (d - 1.5)). The seminar room's depth is 2% short of its SIFT points at 1.5 m,
    3% at 2-2.5 m, 5% at 3-3.5 m; another room's (office ba9b73b8) is 6% long at 1.5 m and right at
    3 m; desk 3d2ce85f is within 1% to 3 m. `PHONE_DEPTH` uses -0.02."""
    seed: int = 0


PHONE_DEPTH = DepthError(frame_scale=0.025, far_bias=-0.02)
"""Phone depth with the systematic errors real scans show against their SIFT points (per-frame
scale, distance-dependent bias); `DepthError()` has only random noise, holes and outliers."""


def path_length(centres: np.ndarray) -> np.ndarray:
    """Distance walked up to each frame."""
    steps = np.linalg.norm(np.diff(centres, axis=0), axis=1)
    return np.concatenate([[0.0], np.cumsum(steps)])


def track(centres: np.ndarray, rotations: np.ndarray, error: TrackingError = TrackingError()) -> tuple[np.ndarray, np.ndarray]:
    """Tracked centres (N x 3) and world-from-camera rotations (N x 3 x 3) for a true path.

    Like WebXR, the tracked world starts where the true one does (the first pose is exact) and
    goes wrong as the phone moves on.
    """
    rng = np.random.default_rng(error.seed)
    walked = path_length(centres)
    # Drift: a velocity error that turns slowly, integrated along the path; 30% of it vertical.
    direction = _smooth_noise(rng, walked, 3.0, 3)
    direction *= [1.0, 0.3, 1.0]
    direction /= np.linalg.norm(direction, axis=1, keepdims=True) + 1e-12
    steps = np.diff(walked, prepend=0.0)[:, None]
    drift = np.cumsum(error.drift * direction * steps, axis=0)

    yaw = np.radians(error.yaw_drift_deg_per_m * walked * np.sign(rng.standard_normal()))
    start = centres[0]
    out_c, out_r = [], []
    for k in range(len(centres)):
        turn = _yaw(yaw[k])
        c = start + (1 + error.scale) * turn @ (centres[k] - start) + drift[k]
        jitter = _small_rotation(rng, np.radians(error.jitter_deg))
        out_c.append(c + rng.normal(0, error.jitter_m, 3))
        out_r.append(turn @ jitter @ rotations[k])
    return np.array(out_c), np.array(out_r)


def sensor_depth(true_depth: np.ndarray, error: DepthError = DepthError(), seed: int = 0) -> np.ndarray:
    """A phone depth map (float32 metres, 0 = no value) from true z-depth at image resolution."""
    rng = np.random.default_rng((error.seed, seed))
    h, w = true_depth.shape
    height = max(1, round(error.width * h / w))
    depth = cv2.resize(true_depth.astype(np.float32), (error.width, height), interpolation=cv2.INTER_AREA)
    depth = cv2.GaussianBlur(depth, (0, 0), 0.8)  # depth maps are smoothed across edges
    sigma = error.linear * depth + error.quadratic * depth**2
    noise = rng.standard_normal(depth.shape).astype(np.float32) * sigma
    if error.frame_scale or error.far_bias:  # (no draw otherwise: the same noise as before these two)
        scale = 1 + error.frame_scale * rng.standard_normal()
        depth = depth * np.float32(scale) * (1 + error.far_bias * np.maximum(depth - 1.5, 0)).astype(np.float32)
    depth = depth + noise
    wrong = rng.random(depth.shape) < error.outliers
    depth[wrong] = rng.uniform(0.3, 1.0, wrong.sum()) * depth[wrong]
    depth[(rng.random(depth.shape) < error.holes) | (depth > error.max_range) | (depth <= 0)] = 0
    return depth.astype(np.float32)


def _smooth_noise(rng: np.random.Generator, t: np.ndarray, length: float, dims: int) -> np.ndarray:
    """Random values that change smoothly over `length` (metres walked)."""
    knots = np.arange(0, t[-1] + length + 1e-9, length)
    values = rng.standard_normal((len(knots), dims))
    return np.stack([np.interp(t, knots, values[:, d]) for d in range(dims)], axis=1)


def _yaw(angle: float) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _small_rotation(rng: np.random.Generator, sigma: float) -> np.ndarray:
    vector = rng.normal(0, sigma, 3)
    rotation, _ = cv2.Rodrigues(vector)
    return rotation
