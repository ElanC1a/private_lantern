"""Which frame pairs the classic pipeline matches (pairs.py), and the fall back to every pair.
About 30 seconds: features of a synthetic walk, and one small mapping run."""

from dataclasses import replace

import numpy as np
import pycolmap
import pytest

from reconstruction import sfm
from reconstruction.frames import FrameOptions, extract_keyframes
from reconstruction.pairs import PairOptions, _histograms, frame_pairs
from reconstruction.sfm import SfmOptions, extract_features, run_sfm

from .synthetic_room import render_video

NUM_FRAMES = 72  # once around the room, 5 degrees apart: the last frames look at what the first ones do


@pytest.fixture(scope="module")
def walk(tmp_path_factory):
    directory = tmp_path_factory.mktemp("walk")
    video = render_video(directory / "room.mp4", num_frames=NUM_FRAMES)
    names = extract_keyframes(video.path, directory / "frames", FrameOptions())
    database = directory / "database.db"
    extract_features(database, directory / "frames", names, SfmOptions(max_num_features=1024))
    return database, names, directory / "frames"


def test_few_frames_match_every_pair(walk):
    database, names, _ = walk
    pairs = frame_pairs(database, names[:10])
    assert len(pairs) == 45


def test_neighbours_and_loop_closures_at_a_fraction_of_the_pairs(walk):
    database, names, _ = walk
    options = replace(PairOptions(), exhaustive_below=0)
    pairs = {tuple(p) for p in frame_pairs(database, names, options)}
    n = len(names)
    assert len(pairs) < 0.5 * n * (n - 1) / 2
    index = {name: i for i, name in enumerate(names)}
    for i in range(n - 1):
        assert (names[i], names[i + 1]) in pairs  # the walk is chained
    # The loop closes: frames near the start are matched with frames near the end, which are
    # far apart in time but look at the same wall.
    closing = [(a, b) for a, b in pairs if index[a] < 6 and index[b] >= n - 6]
    assert len(closing) >= 6


def test_frames_of_the_same_place_look_alike():
    # Four places, each with its own kind of features; every frame sees one place, with features
    # shared by all places mixed in (floor, ceiling). The synthetic room above is no test for this:
    # it is covered in coloured noise, so every view of it has the same kind of features.
    # Each kind is a few typical features (a corner of a picture frame, a chair leg), seen with noise.
    rng = np.random.default_rng(1)
    kinds = lambda: rng.random((8, 128), np.float32)  # noqa: E731
    common, places = kinds(), [kinds() for _ in range(4)]
    seen = lambda typical, k: typical[rng.integers(0, 8, k)] + rng.normal(0, 0.03, (k, 128)).astype(np.float32)  # noqa: E731
    frames = [np.concatenate([seen(places[f % 4], 200), seen(common, 300)]) for f in range(24)]
    histograms = _histograms(frames, replace(PairOptions(), words=64, vocabulary_samples=5000))
    similarity = histograms @ histograms.T
    np.fill_diagonal(similarity, -np.inf)
    for f in range(24):
        best = np.argsort(-similarity[f])[:5]
        assert all(b % 4 == f % 4 for b in best)


def test_retrieval_that_places_too_few_frames_falls_back_to_every_pair(tmp_path, walk, monkeypatch):
    # Retrieval that finds almost nothing: only the first 8 frames chained. Mapping places at most
    # those, so every pair is matched and mapping runs again.
    def poor_pairs(database, names, options):
        return [(names[i], names[i + 1]) for i in range(7)]

    monkeypatch.setattr(sfm, "frame_pairs", poor_pairs)
    _, names, frames = walk
    names = names[::2]  # 36 frames, 10 degrees apart: a quick mapping run
    options = SfmOptions(min_frames=10, lens_estimate_frames=0)
    model = run_sfm(frames, names, tmp_path, options)
    assert model.num_reg_images() >= 0.9 * len(names)
    db = pycolmap.Database.open(tmp_path / "database.db")
    assert db.num_matched_image_pairs() > 7
    db.close()
