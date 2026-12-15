"""prepare_scan while frames arrive, then processing: same model, less work left for processing.

Runs both pipelines twice on synthetic rooms (once prepared, once not): about 2-3 minutes on 16 cores.
"""

import os
import shutil

import pycolmap
import pytest

from reconstruction import Options, Scan, reconstruct_scan
from reconstruction.frames import FrameOptions, extract_keyframes
from reconstruction.prepare import Prepared, prepare_scan
from reconstruction.preview import Progress
from reconstruction.sfm import SfmOptions
from reconstruction.xr import XrOptions, reconstruct_xr_scan
from reconstruction.xr.capture import XrScan

from .synthetic_room import render_video
from .test_xr import record

NUM_FRAMES = 100  # over pairs.exhaustive_below, so processing adds look-alike pairs to the prepared neighbours
EVERY = 10  # prepare after this many new frames, as a background job would catch up


def _images(database):
    db = pycolmap.Database.open(database)
    try:
        return db.read_all_images(), db.read_all_cameras()
    finally:
        db.close()


@pytest.fixture(scope="module")
def keyframes(tmp_path_factory):
    directory = tmp_path_factory.mktemp("keyframes")
    video = render_video(directory / "room.mp4", num_frames=NUM_FRAMES)
    names = extract_keyframes(video.path, directory / "frames", FrameOptions(max_frames=NUM_FRAMES))
    return [(directory / "frames" / name).read_bytes() for name in names]


def test_classic_scan_prepared_while_uploading(keyframes, tmp_path):
    prepared = Scan(tmp_path / "prepared")
    for i, jpeg in enumerate(keyframes, 1):
        prepared.add_frame(jpeg)
        if i % EVERY == 0:
            done = prepare_scan(prepared.root)
            assert done.extracted == EVERY and done.matched > 0
    assert prepare_scan(prepared.root).extracted == 0, "nothing new: nothing to do"
    images, cameras = _images(prepared.database)
    assert len(images) == NUM_FRAMES and len(cameras) == 1

    plain = Scan(tmp_path / "plain")
    for jpeg in keyframes:
        plain.add_frame(jpeg)

    results = {}
    for name, scan in (("prepared", prepared), ("plain", plain)):
        progress = Progress(scan, None)
        model, registered = reconstruct_scan(scan, progress=progress)
        results[name] = (len(model.points), registered, progress.timings)
    (points, registered, timings), (plain_points, plain_registered, plain_timings) = results["prepared"], results["plain"]
    assert registered == plain_registered >= 0.95 * NUM_FRAMES
    assert points == pytest.approx(plain_points, rel=0.05)
    assert timings.get("features", 0) < 0.2 * plain_timings["features"]
    print("seconds per stage, prepared:", timings, "plain:", plain_timings)


def test_one_call_prepares_at_most_max_frames_and_long_scans_are_left_alone(keyframes, tmp_path):
    scan = Scan(tmp_path / "scan")
    for jpeg in keyframes[:30]:
        scan.add_frame(jpeg)
    assert prepare_scan(scan.root, should_stop=lambda: True) == Prepared(), "asked to stop before the first step"
    counts = [prepare_scan(scan.root, max_frames=12).extracted for _ in range(4)]
    assert counts == [12, 12, 6, 0], "in arrival order, the rest on the next calls"
    db = pycolmap.Database.open(scan.database)
    try:
        assert db.num_matched_image_pairs() == sum(min(8, 29 - i) for i in range(30)), "every neighbour pair, once all were extracted"
    finally:
        db.close()

    longer = Scan(tmp_path / "longer")
    for jpeg in keyframes[:30]:
        longer.add_frame(jpeg)
    options = Options(sfm=SfmOptions(max_mapped_frames=20))
    assert prepare_scan(longer.root, options) == Prepared(), "processing picks which frames it maps from the whole scan"
    assert not longer.database.exists()


def _copy_frame(source: XrScan, target: XrScan, name: str) -> None:
    target.start()
    target.scan.frames_dir.mkdir(parents=True, exist_ok=True)
    stem = os.path.splitext(name)[0]
    for directory, into in ((source.scan.frames_dir, target.scan.frames_dir), (source.xr_dir, target.xr_dir)):
        for path in directory.glob(f"{stem}.*"):
            shutil.copy(path, into / path.name)


def test_xr_scan_prepared_while_uploading(tmp_path):
    plain = record(tmp_path / "plain")
    prepared = XrScan(tmp_path / "prepared")
    names = plain.scan.frame_names()
    for i, name in enumerate(names, 1):
        _copy_frame(plain, prepared, name)
        if i % EVERY == 0:
            assert prepare_scan(prepared.root).extracted == EVERY
    images, cameras = _images(prepared.scan.database)
    assert len(images) == len(names) and len(cameras) == 1, "one phone lens: one camera"

    options = XrOptions()
    results = {}
    for label, scan in (("prepared", prepared), ("plain", plain)):
        progress = Progress(scan.scan, None)
        model, info = reconstruct_xr_scan(scan, options, progress=progress)
        results[label] = (len(model.points), info.num_registered, progress.timings)
    (points, registered, timings), (plain_points, plain_registered, plain_timings) = results["prepared"], results["plain"]
    assert registered == plain_registered
    assert points == pytest.approx(plain_points, rel=0.05)
    assert timings.get("features", 0) < 0.2 * plain_timings["features"]
    print("seconds per stage, prepared:", timings, "plain:", plain_timings)

    # Processing again reuses everything (it used to start from an empty database).
    progress = Progress(prepared.scan, None)
    reconstruct_xr_scan(prepared, options, progress=progress)
    assert progress.timings.get("features", 0) < 0.2 * plain_timings["features"]


def test_xr_database_from_classic_processing_is_not_reused(tmp_path):
    scan = record(tmp_path / "scan", num_frames=12, depth=False)
    database = scan.scan.database
    db = pycolmap.Database.open(database)
    try:
        db.write_camera(pycolmap.Camera(model="SIMPLE_RADIAL", width=640, height=480, params=[500, 320, 240, 0]))
    finally:
        db.close()
    assert prepare_scan(scan.root).extracted == 0, "a self-calibrated camera: leave it to processing, which replaces the database"
