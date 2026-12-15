"""Which frames to match with each other, judged from where WebXR says they were taken.

Without poses, the classic pipeline has to guess which frames overlap from how alike they look
(reconstruction/pairs.py). With poses, two frames are worth
matching exactly when they see the same part of the room: their viewing directions are similar
and the spot one looks at is in the other's picture. That includes the end of a walk around the
room meeting its start, so loops still close, at a fraction of the pairs.
"""

from dataclasses import dataclass

import numpy as np

from .capture import XrFrame


@dataclass(frozen=True)
class PairOptions:
    max_angle: float = 60.0
    """Degrees between viewing directions. SIFT matches poorly beyond that."""

    max_pairs_per_frame: int = 20
    """Each frame is matched with at most this many others, the most similar views first."""

    default_depth: float = 2.5
    """Distance to what a frame shows when the phone sent no depth, in metres (a room's walls)."""

    margin: float = 0.1
    """How far outside the picture (as a share of its size) the looked-at spot may fall."""

    neighbours: int = 2
    """Always match each frame with this many following frames: they nearly always overlap."""


def overlapping_pairs(frames: list[XrFrame], options: PairOptions = PairOptions(), depths: dict[str, float] | None = None) -> list[tuple[int, int]]:
    """Index pairs (i < j) of frames to match."""
    n = len(frames)
    if n < 2:
        return []
    centres = np.array([f.centre for f in frames])
    forward = np.array([f.rotation[:, 2] for f in frames])
    depth = np.array([(depths or {}).get(f.name, options.default_depth) for f in frames])
    targets = centres + forward * depth[:, None]  # the spot each frame looks at

    angle = np.degrees(np.arccos(np.clip(forward @ forward.T, -1, 1)))
    sees = _sees(frames, targets, options.margin)  # sees[i, j]: frame i has frame j's spot in view
    overlap = (sees | sees.T) & (angle <= options.max_angle)
    np.fill_diagonal(overlap, False)

    # The most similar views first: small turn, short distance between the spots they look at.
    gap = np.linalg.norm(targets[:, None] - targets[None], axis=2)
    score = angle / options.max_angle + gap / np.maximum(depth[:, None], 0.5)
    pairs = set()
    for i in range(n):
        candidates = np.flatnonzero(overlap[i])
        for j in candidates[np.argsort(score[i, candidates])][: options.max_pairs_per_frame]:
            pairs.add((min(i, int(j)), max(i, int(j))))
        for j in range(i + 1, min(n, i + 1 + options.neighbours)):
            pairs.add((i, j))
    return sorted(pairs)


def _sees(frames: list[XrFrame], points: np.ndarray, margin: float) -> np.ndarray:
    """sees[i, j]: points[j] is in front of frame i and inside its picture (plus a margin)."""
    result = np.zeros((len(frames), len(points)), bool)
    for i, frame in enumerate(frames):
        local = (points - frame.centre) @ frame.rotation  # world → camera axes
        z = local[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            u = frame.focal[0] * local[:, 0] / z + frame.principal_point[0]
            v = frame.focal[1] * local[:, 1] / z + frame.principal_point[1]
        mu, mv = margin * frame.width, margin * frame.height
        result[i] = (z > 0.1) & (u > -mu) & (u < frame.width + mu) & (v > -mv) & (v < frame.height + mv)
    return result
