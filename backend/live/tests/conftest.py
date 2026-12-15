import pytest

from reconstruction.frames import FrameOptions, extract_keyframes
from reconstruction.tests.synthetic_room import render_video


@pytest.fixture(scope="session")
def room_frames(tmp_path_factory) -> list[bytes]:
    """JPEGs of a walk once around the synthetic room, in order."""
    directory = tmp_path_factory.mktemp("room")
    video = render_video(directory / "room.mp4", num_frames=40)
    names = extract_keyframes(video.path, directory / "frames", FrameOptions())
    return [(directory / "frames" / name).read_bytes() for name in names]
