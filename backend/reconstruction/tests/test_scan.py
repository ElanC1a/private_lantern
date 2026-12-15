"""Frame storage of a scan. Fast: no COLMAP."""

from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import pytest

from reconstruction.scan import FrameError, FrameLimits, Scan


def jpeg(width: int = 640, height: int = 480, seed: int = 0) -> bytes:
    image = np.random.default_rng(seed).integers(0, 255, (height, width, 3), dtype=np.uint8)
    return cv2.imencode(".jpg", image)[1].tobytes()


def test_frames_are_stored_in_order_with_metadata(tmp_path):
    scan = Scan(tmp_path)
    first = scan.add_frame(jpeg(seed=0), heading=90.0, tilt=-5.0)
    second = scan.add_frame(jpeg(seed=1))
    assert [first.name, second.name] == ["frame_00000.jpg", "frame_00001.jpg"]

    frames = scan.frames()
    assert [f.name for f in frames] == scan.frame_names() == [first.name, second.name]
    assert (frames[0].heading, frames[0].tilt) == (90.0, -5.0)
    assert (frames[1].heading, frames[1].tilt) == (None, None)
    assert frames[0].sharpness > 0


def test_large_frames_are_downscaled(tmp_path):
    scan = Scan(tmp_path)
    frame = scan.add_frame(jpeg(1920, 1080), limits=FrameLimits(max_image_size=1280))
    stored = cv2.imread(str(scan.frames_dir / frame.name))
    assert stored.shape[:2] == (720, 1280)


def test_parallel_uploads_never_overwrite_each_other(tmp_path):
    scan = Scan(tmp_path)
    with ThreadPoolExecutor(8) as pool:
        names = list(pool.map(lambda seed: scan.add_frame(jpeg(seed=seed)).name, range(32)))
    assert sorted(names) == scan.frame_names() == [f"frame_{i:05d}.jpg" for i in range(32)]
    assert not list(scan.frames_dir.glob(".incoming-*"))


@pytest.mark.parametrize(
    ("data", "kwargs", "code"),
    [
        (b"not an image", {}, "unreadable_frame"),
        (jpeg(560, 320), {}, "frame_too_small"),
        (jpeg(), {"heading": float("nan")}, "invalid_metadata"),
    ],
)
def test_unusable_frames_are_rejected(tmp_path, data, kwargs, code):
    scan = Scan(tmp_path)
    with pytest.raises(FrameError) as raised:
        scan.add_frame(data, **kwargs)
    assert raised.value.error.code == code
    assert scan.frame_names() == []


def test_full_scan_rejects_more_frames(tmp_path):
    scan, limits = Scan(tmp_path), FrameLimits(max_frames=2)
    scan.add_frame(jpeg(seed=0), limits=limits)
    scan.add_frame(jpeg(seed=1), limits=limits)
    with pytest.raises(FrameError) as raised:
        scan.add_frame(jpeg(seed=2), limits=limits)
    assert raised.value.error.code == "scan_full"


def test_pick_sharpest_keeps_the_sharpest_of_each_stretch_in_order():
    from reconstruction.frames import pick_sharpest

    names = [f"f{i}" for i in range(10)]
    scores = [1, 5, 2, 9, 1, 1, 7, 3, 0, 4]
    assert pick_sharpest(names, scores, 4) == ["f1", "f3", "f6", "f9"]  # stretches 0-2, 3-4, 5-7, 8-9
    assert pick_sharpest(names, scores, 20) == names
