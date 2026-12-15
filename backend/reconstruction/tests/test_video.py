"""Video preprocessing (video.py): how many frames, which ones, and which videos are refused."""

import cv2
import numpy as np
import pytest

from reconstruction import Scan
from reconstruction.frames import VideoInfo, VideoRequirementError
from reconstruction.video import RULES, check, frame_count, probe, split_video


@pytest.mark.parametrize(
    ("seconds", "frames"),
    [
        (2, 20),  # the shortest video: 10 per second, the 20 frames processing needs
        (5, 50),  # still 10 per second
        (12, 60),  # 5 per second: denser than 3, so short clips still give 60
        (20, 60),  # 3 per second from here
        (120, 360),
        (300, 900),  # 5 minutes fill the scan
        (1800, 900),  # longer ones are spread over the same 900
    ],
)
def test_frame_count_follows_the_length(seconds, frames):
    assert frame_count(seconds) == frames


def test_frame_count_never_exceeds_the_video_or_the_room_left():
    assert frame_count(5, native_frames=12) == 12
    assert frame_count(120, room=100) == 100


def info(seconds=60, width=1920, height=1080, fps=30):
    return VideoInfo(width=width, height=height, fps=fps, num_frames=round(seconds * fps))


@pytest.mark.parametrize(
    ("video", "size", "message"),
    [
        (info(seconds=1.5), None, "at least 2s"),
        (info(seconds=31 * 60), None, "at most 30 minutes"),
        (info(width=640, height=352), None, "at least 360p"),
        (info(), 4 * 1024**3, "at most 3.0 GB"),
        (VideoInfo(width=1920, height=1080, fps=30, num_frames=0), None, "no frames"),
    ],
)
def test_only_videos_that_cannot_work_are_refused(video, size, message):
    with pytest.raises(VideoRequirementError, match=message):
        check(video, size_bytes=size)


def test_everything_else_only_warns():
    assert check(info()) == []
    assert check(info(seconds=600))
    assert check(info(seconds=4, width=640, height=360)) == [
        "Short video (4s): it may not see the whole room.",
        "Low resolution (360p): 720p or 1080p gives better models.",
    ]


def write_video(path, frames, fps=10):
    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    for frame in frames:
        writer.write(frame)
    writer.release()
    return path


def textured(seed, blur=0):
    image = np.random.default_rng(seed).integers(0, 255, (360, 640, 3), dtype=np.uint8)
    image = cv2.resize(cv2.resize(image, (80, 45)), (640, 360), interpolation=cv2.INTER_NEAREST)  # blocks survive the codec
    return cv2.GaussianBlur(image, (0, 0), blur) if blur else image


def test_split_keeps_the_sharpest_frame_of_each_stretch_and_skips_blank_ones(tmp_path):
    # 3 s at 10 fps → 30 frames, 10 per second: every frame is its own stretch, so use 60 frames in
    # 6 s instead and ask for 30 stretches of 2: in each, one sharp and one blurred frame.
    frames, sharp = [], []
    for i in range(30):
        pair = [textured(i, blur=4), textured(i)] if i % 2 else [textured(i), textured(i, blur=4)]
        sharp.append(1 if i % 2 else 0)
        frames += pair
    frames[0] = frames[1] = np.zeros_like(frames[0])  # a covered lens at the start
    video = write_video(tmp_path / "v.mp4", frames)
    kept = []
    rules = type(RULES)(frames_per_second=5, short_video_frames=0)
    stored = split_video(video, kept.append, room=900, rules=rules)
    assert stored == 29 == len(kept)  # the blank first stretch gives nothing
    blurred = textured(1, blur=4)
    for frame in kept:
        assert cv2.Laplacian(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() > 2 * cv2.Laplacian(cv2.cvtColor(blurred, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()


def test_probe_and_add_video(tmp_path):
    video = write_video(tmp_path / "v.mp4", [textured(i) for i in range(40)])
    found = probe(video)
    assert (found.width, found.height, found.num_frames) == (640, 360, 40) and found.duration == pytest.approx(4)
    scan = Scan(tmp_path / "scan")
    frames = scan.add_video(video)
    assert len(frames) == 40 == len(scan.frame_names())  # 4 s at 10 per second
    with pytest.raises(VideoRequirementError, match="could not be opened"):
        probe(tmp_path / "missing.mp4")


def test_a_camera_held_still_gives_only_the_stale_frames(tmp_path):
    still = [textured(0)] * 60  # 6 s of one view: 60 stretches at 10 per second
    kept = []
    split_video(write_video(tmp_path / "still.mp4", still), kept.append, room=900)
    assert len(kept) == 1  # nothing new after the first frame, not even a small change


def test_the_gate_drops_blurred_and_repeated_views():
    from reconstruction.video import Gate, look

    gate = Gate()
    sharp = [look(textured(i)) for i in range(6)]
    assert all(gate.keep(i, seen) for i, seen in enumerate(sharp))  # new views, all sharp
    assert not gate.keep(6, look(textured(5)))  # the same view again
    assert not gate.keep(7, look(textured(7, blur=6)))  # new, but blurred next to the recent ones
    assert gate.keep(8, look(textured(8)))


def rotated(path):
    """Tag a video written by OpenCV the way phones tag portrait recordings: the picture is stored
    landscape and the track's display matrix turns it by 90° (ffprobe: rotation -90)."""
    data = bytearray(path.read_bytes())
    matrix = data.find(b"tkhd") + 4 + 4 + 20 + 8 + 8  # version 0 header, reserved, layer..volume
    data[matrix : matrix + 36] = np.array([0, 1 << 16, 0, -(1 << 16), 0, 0, 0, 0, 1 << 30], ">i4").tobytes()
    path.write_bytes(bytes(data))
    return path


def phone_video(path, width, height, frames=25):  # 2.5 s at 10 fps
    blocks = [np.random.default_rng(i).integers(0, 255, (height // 24, width // 24, 3), dtype=np.uint8) for i in range(frames)]
    return write_video(path, [cv2.resize(b, (width, height), interpolation=cv2.INTER_NEAREST) for b in blocks])


@pytest.mark.parametrize(
    ("width", "height", "tag", "stored"),
    [
        (1920, 1080, False, (1280, 720)),  # landscape 1080p
        (1080, 1920, False, (720, 1280)),  # portrait, stored upright
        (1920, 1080, True, (720, 1280)),  # portrait as phones store it: landscape + rotation tag
        (3840, 2160, False, (1280, 720)),  # 4K
        (1280, 720, False, (1280, 720)),  # 720p: kept as it is
    ],
)
def test_frames_keep_the_full_1280_px_on_the_long_side(tmp_path, width, height, tag, stored):
    video = phone_video(tmp_path / "v.mp4", width, height)
    if tag:
        video = rotated(video)
    found = probe(video)
    assert (found.width, found.height) == ((height, width) if tag else (width, height))  # as shown, turned upright
    scan = Scan(tmp_path / "scan")
    frames = scan.add_video(video)
    assert frames
    sizes = {cv2.imread(str(scan.frames_dir / f.name)).shape[1::-1] for f in frames}
    assert sizes == {stored}
