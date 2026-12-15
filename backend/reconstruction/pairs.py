"""Which frame pairs to match, for scans without camera poses (the classic pipeline).

Matching every pair (exhaustive) grows with the square of the frame count: 150 frames are 11,175
pairs, and matching them was the slowest stage of processing. Most of those pairs share nothing:
a frame of one wall and a frame of the opposite wall. Two kinds of pairs are worth matching:

1. **Neighbours in time:** frames a few steps apart nearly always overlap. They chain the walk.
2. **Frames that look alike:** the end of a walk around the room meeting its start (a loop
   closure), or coming back to a corner filmed earlier. Without poses these are found by
   comparing the frames' SIFT features as a whole (image retrieval with a bag of visual words):
   the features of all frames are grouped into a small vocabulary of visual words (k-means), each
   frame becomes a histogram of its words, weighted by how rare each word is (tf-idf), and frames
   with similar histograms are likely to show the same part of the room.

Each frame is matched with its next `neighbours` frames and its `similar` most alike frames, so
the pairs grow linearly with the frame count. Everything runs on the features already in the
database, in about a second for 150 frames; no vocabulary file is downloaded.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pycolmap

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PairOptions:
    neighbours: int = 8
    """Each frame is matched with this many following frames."""

    similar: int = 12
    """And with this many of the frames that look most alike (beyond its neighbours)."""

    exhaustive_below: int = 40
    """Scans with fewer frames match every pair: few enough to be cheap, and the safest."""

    words: int = 1024
    """Size of the visual vocabulary."""

    features_per_frame: int = 600
    """Features per frame used to describe it (a random sample): plenty for a histogram."""

    vocabulary_samples: int = 60_000
    """Features the vocabulary is learnt from, sampled over all frames."""

    iterations: int = 8
    """k-means iterations for the vocabulary."""

    seed: int = 0


def frame_pairs(database: Path, names: list[str], options: PairOptions = PairOptions()) -> list[tuple[str, str]]:
    """Pairs of frame names to match, `names` in recording order."""
    n = len(names)
    if n < options.exhaustive_below:
        return [(names[i], names[j]) for i in range(n) for j in range(i + 1, n)]
    histograms = _histograms(_descriptors(database, names), options)
    similarity = histograms @ histograms.T
    pairs: set[tuple[int, int]] = set()
    for i in range(n):
        for j in range(i + 1, min(n, i + 1 + options.neighbours)):
            pairs.add((i, j))
        score = similarity[i].copy()
        score[max(0, i - options.neighbours) : i + options.neighbours + 1] = -np.inf  # itself and its neighbours: matched anyway
        for j in np.argsort(-score)[: options.similar]:
            if np.isfinite(score[j]):
                pairs.add((min(i, int(j)), max(i, int(j))))
    log.info("matching %d pairs of %d frames (every pair would be %d)", len(pairs), n, n * (n - 1) // 2)
    return [(names[i], names[j]) for i, j in sorted(pairs)]


def _descriptors(database: Path, names: list[str]) -> list[np.ndarray]:
    """RootSIFT descriptors per frame (float32, L2-normalised): compares better than raw SIFT."""
    db = pycolmap.Database.open(database)
    try:
        by_name = {image.name: image.image_id for image in db.read_all_images()}
        raw = [np.asarray(_data(db.read_descriptors(by_name[name])), np.float32) for name in names]
    finally:
        db.close()
    out = []
    for d in raw:
        d = d[:, :128] if d.ndim == 2 else np.zeros((0, 128), np.float32)
        d = np.sqrt(d / np.maximum(d.sum(axis=1, keepdims=True), 1e-9))
        out.append(d)
    return out


def _data(descriptors):
    """pycolmap returns an array or, in newer versions, an object holding one."""
    return getattr(descriptors, "data", descriptors)


def _histograms(descriptors: list[np.ndarray], options: PairOptions) -> np.ndarray:
    """One tf-idf weighted, L2-normalised word histogram per frame."""
    rng = np.random.default_rng(options.seed)
    per_frame = [d[rng.choice(len(d), min(len(d), options.features_per_frame), replace=False)] for d in descriptors]
    pool = np.concatenate([d for d in per_frame if len(d)]) if any(len(d) for d in per_frame) else np.zeros((0, 128), np.float32)
    if len(pool) < options.words:
        return np.eye(len(descriptors), dtype=np.float32)  # too few features to compare: neighbours only
    sample = pool[rng.choice(len(pool), min(len(pool), options.vocabulary_samples), replace=False)]
    words = _kmeans(sample, options.words, options.iterations, rng)

    counts = np.zeros((len(descriptors), options.words), np.float32)
    for i, d in enumerate(per_frame):
        if len(d):
            np.add.at(counts[i], _nearest(d, words), 1)
    idf = np.log(len(descriptors) / np.maximum((counts > 0).sum(axis=0), 1))
    histograms = np.sqrt(counts) * idf  # square root: a word repeated on a patterned surface counts less
    return histograms / np.maximum(np.linalg.norm(histograms, axis=1, keepdims=True), 1e-9)


def _kmeans(points: np.ndarray, k: int, iterations: int, rng: np.random.Generator) -> np.ndarray:
    centres = points[rng.choice(len(points), k, replace=False)].copy()
    for _ in range(iterations):
        label = _nearest(points, centres)
        sums = np.zeros_like(centres)
        np.add.at(sums, label, points)
        size = np.bincount(label, minlength=k)
        filled = size > 0
        centres[filled] = sums[filled] / size[filled, None]
        centres[~filled] = points[rng.choice(len(points), int((~filled).sum()), replace=False)]  # empty words start again
    return centres


def _nearest(points: np.ndarray, centres: np.ndarray, chunk: int = 20_000) -> np.ndarray:
    """Index of the nearest centre per point (squared distances via one matrix product per chunk)."""
    norms = (centres**2).sum(axis=1)
    out = np.empty(len(points), np.int64)
    for start in range(0, len(points), chunk):
        block = points[start : start + chunk]
        out[start : start + chunk] = np.argmin(norms[None] - 2 * block @ centres.T, axis=1)
    return out
