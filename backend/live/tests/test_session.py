"""LiveSession on the synthetic room."""

from live.feedback import CompletenessCriteria
from live.mapper import MapperOptions
from live.protocol import FrameHeader, encode_frame
from live.session import LiveOptions, LiveSession
from reconstruction import Scan

OPTIONS = LiveOptions(
    mapper=MapperOptions(map_every=20, min_frames_to_map=20),
    criteria=CompletenessCriteria(min_frames=30),
    max_frames_per_step=None,  # analyse every frame, so the counts below are exact
)


def test_scan_becomes_complete_after_a_full_turn(room_frames, tmp_path):
    session = LiveSession(Scan(tmp_path), OPTIONS)
    progress = []
    for i, jpeg in enumerate(room_frames):
        ack = session.add_frame(encode_frame(jpeg, FrameHeader(captured_at=float(i))))
        assert ack.accepted and ack.captured_at == i
        if i % 10 == 9:  # as if frames arrived faster than analysis
            progress.append(session.analyze())

    first, last = progress[0], session.analyze(final=True)
    assert (first.registered, first.coverage_source, first.complete) == (None, "none", False)
    assert "keep_going" in [h.code for h in first.hints]
    assert last.frames == 40 and last.registered >= 36
    assert last.coverage_source == "model"
    assert last.complete, last.hints


def test_phone_heading_gives_coverage_before_any_model(room_frames, tmp_path):
    session = LiveSession(Scan(tmp_path), OPTIONS)
    for i, jpeg in enumerate(room_frames[:12]):
        session.add_frame(encode_frame(jpeg, FrameHeader(heading=30.0 * i)))
    progress = session.analyze()
    assert progress.coverage_source == "heading"
    assert all(progress.coverage)


def test_rejected_frames_do_not_end_the_session(tmp_path):
    session = LiveSession(Scan(tmp_path), OPTIONS)
    assert session.add_frame(b"\x00").error.code == "malformed_message"
    assert session.add_frame(encode_frame(b"not a jpeg")).error.code == "unreadable_frame"
    assert session.analyze().frames == 0


def test_structure_once_per_rebuild_and_a_pose_for_every_new_frame(room_frames, tmp_path):
    import numpy as np

    session = LiveSession(Scan(tmp_path), OPTIONS)
    for jpeg in room_frames[:20]:
        session.add_frame(encode_frame(jpeg))
    assert session.take_structure() is None  # no model yet
    session.analyze()
    session.mapper.wait()  # the rebuild runs in the background
    structure = session.take_structure()
    assert structure is not None and session.take_structure() is None  # only once per rebuild
    assert structure.version == 1 and structure.frames == 20
    assert 0 < len(structure.points) == len(structure.colors) <= 3000
    assert len(structure.cameras) >= 18

    for jpeg in room_frames[20:30]:
        session.add_frame(encode_frame(jpeg))
    session.analyze()
    pose = session.take_pose()
    assert pose is not None and session.take_pose() is None
    assert pose.version == structure.version and pose.pose.name == "frame_00029.jpg" and pose.inliers >= 15
    assert len(pose.points) > 100  # triangulated while placing frames 20-29: the overlay grows live

    # The overlay: the structure plus the points streamed since, drawn from the newest pose, lands
    # inside the camera image. (By frame 29 the camera faces walls the 20-frame model never saw:
    # only the streamed points cover them.)
    p = pose.pose
    assert (p.width, p.height) == (640, 480)
    rt = np.array(p.cam_from_world)
    cam = np.array(structure.points + pose.points) @ rt[:, :3].T + rt[:, 3]
    front = cam[cam[:, 2] > 0]
    u = p.fx * front[:, 0] / front[:, 2] + p.cx
    v = p.fy * front[:, 1] / front[:, 2] + p.cy
    assert ((u >= 0) & (u < p.width) & (v >= 0) & (v < p.height)).sum() > 100


def test_when_behind_only_the_newest_frame_is_analysed(room_frames, tmp_path):
    from dataclasses import replace

    session = LiveSession(Scan(tmp_path), replace(OPTIONS, max_frames_per_step=2))
    for jpeg in room_frames[:20]:
        session.add_frame(encode_frame(jpeg))
    session.analyze(final=True)  # 20 new frames at once: catch up with the newest
    assert session._names == ["frame_00019.jpg"]
    for jpeg in room_frames[20:22]:
        session.add_frame(encode_frame(jpeg))
    progress = session.analyze()  # within the limit: both analysed
    assert session._names[-2:] == ["frame_00020.jpg", "frame_00021.jpg"]
    assert progress.frames == 22  # every frame is still stored and counted
