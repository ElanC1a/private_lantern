"""What the phone measures besides poses and depth (WebXR pipeline): its sharpness scores, its
map of the room with WebXR's planes (reconstruction/xr/roommap.py), and the depth-only frames it
sends besides the keyframes."""

import json
import shutil
from dataclasses import replace

import numpy as np
import pytest

from types import SimpleNamespace

import cv2

from reconstruction.xr import XrOptions, XrScan, _check_correction, _drop_blurry, _thin_between, bare_model, depth_frames, reconstruct_xr_scan
from reconstruction import FrameError
from reconstruction.xr.capture import XrFrame
from reconstruction.xr.roommap import RoomMap, bounds, clean
from reconstruction.xr.triangulate import TriangulationOptions

from .synthetic_room import ROOM
from .test_xr import NUM_FRAMES, in_world, recorded, surface_distance  # noqa: F401  (module fixture)


def room_map(lo=(-2.5, 0.0, -2.0), hi=(2.5, 2.6, 2.0), planes=True, cells=True) -> RoomMap:
    """The map a phone would send for a box room: four wall planes, the floor, tall cells along the walls."""
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    corners = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    walls = [
        {"orientation": "vertical", "polygon": [(a[0], y, a[1]) for a, y in ((a, y0), (b, y0), (b, y1), (a, y1))]}
        for a, b in zip(corners, corners[1:] + corners[:1])
    ]
    floor = {"orientation": "horizontal", "polygon": [(x, y0, z) for x, z in corners]}
    tall = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        for t in np.linspace(0, 1, 40):
            x, z = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
            tall.append((int(np.floor(x / 0.1)), int(np.floor(z / 0.1)), y0, y1, 1))
    return RoomMap(
        cell=0.1,
        floor_y=y0,
        cells=tall if cells else [],
        planes=[*walls, floor] if planes else [],
        path=[(0.8 * np.cos(a), 1.4, 0.8 * np.sin(a)) for a in np.linspace(0, 6, 30)],
    )


def points_in_and_out(rng):
    inside = rng.uniform([-2.4, 0.0, -1.9], [2.4, 2.5, 1.9], (2000, 3))
    window = rng.uniform([3.2, 0.5, -1.0], [6.0, 2.0, 1.0], (300, 3))  # outside, seen through a window
    below = rng.uniform([-2.0, -0.8, -1.5], [2.0, -0.3, 1.5], (100, 3))  # a reflection in the floor
    return np.concatenate([inside, window, below]), 2000


def test_planes_outline_the_room_and_clean_what_is_outside():
    room = bounds(room_map(cells=False))
    assert room.source == "planes" and abs(room.floor_y) < 1e-9
    xyz, num_inside = points_in_and_out(np.random.default_rng(0))
    keep = clean(xyz, room)
    assert keep[:num_inside].all() and not keep[num_inside:].any()


def test_without_planes_the_map_cells_outline_the_room():
    room = bounds(room_map(planes=False))
    assert room.source == "map"
    xyz, num_inside = points_in_and_out(np.random.default_rng(1))
    keep = clean(xyz, room)
    assert keep[:num_inside].mean() > 0.99 and not keep[num_inside:].any()
    assert bounds(room_map(planes=False)).source == "map"  # no planes sent: cells


def test_a_map_that_would_remove_most_of_the_model_is_not_trusted():
    corner = bounds(room_map(lo=(-2.5, 0.0, -2.0), hi=(-1.0, 2.6, -1.0)))  # the phone saw one corner
    xyz, _ = points_in_and_out(np.random.default_rng(2))
    assert clean(xyz, corner).all()


def with_planes(room: RoomMap, planes: list) -> RoomMap:
    return RoomMap.model_validate({**room.model_dump(), "planes": [p if isinstance(p, dict) else p.model_dump() for p in planes]})


def test_wall_planes_on_one_side_of_the_walk_are_not_trusted():
    full = room_map()
    two_walls = [p for p in full.planes if p.orientation == "vertical"][:2]  # 9 m of wall, one corner of the room
    room = bounds(with_planes(full, [*two_walls, full.planes[-1]]))
    assert room.source == "map"  # the tall cells outline the whole room
    xyz, num_inside = points_in_and_out(np.random.default_rng(4))
    keep = clean(xyz, room)
    assert keep[:num_inside].mean() > 0.99 and not keep[num_inside:].any()


def test_the_floor_is_the_largest_plane_well_below_the_phone_not_a_big_desk():
    full = room_map()
    desk = {"orientation": "horizontal", "polygon": [(-1.0, 0.75, -0.5), (1.5, 0.75, -0.5), (1.5, 0.75, 0.5), (-1.0, 0.75, 0.5)]}
    small_floor = {"orientation": "horizontal", "polygon": [(-0.5, 0.0, -0.5), (0.5, 0.0, -0.5), (0.5, 0.0, 0.5), (-0.5, 0.0, 0.5)]}
    with_desk = with_planes(full, [*full.planes[:4], desk, small_floor])  # the desk is the larger plane, too high
    assert abs(bounds(with_desk).floor_y) < 1e-9
    below_floor = {"orientation": "horizontal", "polygon": [(x, -0.15, z) for x, _, z in small_floor["polygon"]]}
    with_desk = with_planes(full, [*full.planes, desk, below_floor])  # a small stray plane under the floor
    assert abs(bounds(with_desk).floor_y) < 1e-9
    no_floor_plane = with_planes(full, [*full.planes[:4], desk])  # too little below the phone (1.4 m): the map's floor
    assert abs(bounds(no_floor_plane).floor_y) < 1e-9
    under_desk = np.random.default_rng(5).uniform([-1.0, 0.05, -0.5], [1.5, 0.5, 0.5], (200, 3))  # chair, bag, desk legs
    assert clean(under_desk, bounds(no_floor_plane)).all()


def test_the_floor_of_a_tiered_hall_is_its_lowest_large_tier():
    """A lecture hall: the middle tier is the largest plane, the front rows sit 25 cm lower on a
    smaller one. The floor is the lower tier, so the front rows are not cut away as "below the floor"."""
    full = room_map()

    def tier(y, x0, x1):
        return {"orientation": "horizontal", "polygon": [(x0, y, -2.0), (x1, y, -2.0), (x1, y, 2.0), (x0, y, 2.0)]}

    hall = with_planes(full, [*full.planes[:4], tier(0.0, -1.5, 2.5), tier(-0.25, -2.5, -1.5)])  # 16 m² and 4 m²
    assert abs(bounds(hall).floor_y + 0.25) < 1e-9
    front_rows = np.random.default_rng(6).uniform([-2.4, -0.25, -1.9], [-1.6, 0.8, 1.9], (200, 3))
    assert clean(front_rows, bounds(hall)).all()


def test_coverage_is_the_share_of_the_walls_with_model_points():
    room = bounds(room_map(cells=False))
    rng = np.random.default_rng(3)
    on_two_walls = np.c_[rng.uniform(-2.5, 2.5, 4000), rng.uniform(0, 2.6, 4000), np.where(rng.random(4000) < 0.5, -2.0, 2.0)]
    assert 0.5 < room.coverage(on_two_walls) < 0.65  # the long walls: 10 of 18 m
    all_walls = np.concatenate([on_two_walls, np.c_[np.where(rng.random(4000) < 0.5, -2.5, 2.5), rng.uniform(0, 2.6, 4000), rng.uniform(-2, 2, 4000)]])
    assert room.coverage(all_walls) > 0.97


def frame(i, sharpness, depth_only=False, pose=None, depth_size=None):
    return XrFrame(name=f"frame_{i:05d}.jpg", world_from_camera=np.c_[np.eye(3), np.zeros(3)] if pose is None else pose,
                   focal=(500, 500), principal_point=(320, 240), width=640, height=480, time=100.0 * i,
                   sharpness=sharpness, depth_only=depth_only, depth_size=depth_size)


def test_much_blurrier_frames_than_their_neighbours_are_dropped():
    scores = [100.0] * 30
    scores[7] = scores[20] = 30.0
    kept, dropped = _drop_blurry([frame(i, s) for i, s in enumerate(scores)], XrOptions())
    assert dropped == 2 and {f.name for f in kept}.isdisjoint({"frame_00007.jpg", "frame_00020.jpg"})
    # with depth they stay, for their depth alone: the phone showed what they hit as uploaded
    kept, dropped = _drop_blurry([frame(i, s, depth_size=(160, 120)) for i, s in enumerate(scores)], XrOptions())
    assert dropped == 2 and len(kept) == 30
    assert {f.name for f in kept if f.depth_only} == {"frame_00007.jpg", "frame_00020.jpg"}
    assert _drop_blurry([frame(i, s) for i, s in enumerate(scores)], XrOptions(blur_ratio=None))[1] == 0  # switched off
    assert _drop_blurry([frame(i, None) for i in range(30)], XrOptions())[1] == 0  # the phone sent no scores
    few = [frame(i, 100.0 if i % 2 else 10.0) for i in range(20)]
    assert _drop_blurry(few, XrOptions())[1] == 0  # would leave fewer than min_frames


def test_frames_between_keyframes_are_thinned_evenly_to_the_limit():
    frames = [replace(frame(i, 100.0, depth_only=i % 4 != 0), between=i % 4 != 0) for i in range(400)]  # 100 keyframes, 300 between
    kept, thinned = _thin_between(frames, 100)
    assert thinned == 200 and sum(f.between for f in kept) == 100 and sum(not f.between for f in kept) == 100
    times = [f.time for f in kept if f.between]
    assert times[0] == frames[1].time and times[-1] == frames[-1].time and max(np.diff(times)) <= 500  # spread over the whole scan
    assert _thin_between(frames, None) == (frames, 0) and _thin_between(frames, 300) == (frames, 0)


def test_blank_depth_only_frames_are_not_dropped_as_blurry_nor_judge_the_others():
    frames = [frame(i, 3.0, depth_only=True) if i % 3 == 0 else frame(i, 100.0) for i in range(30)]
    kept, dropped = _drop_blurry(frames, XrOptions())
    assert dropped == 0 and len(kept) == 30


def _yaw(degrees, shift):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array([[c, 0, s, shift[0]], [0, 1, 0, shift[1]], [-s, 0, c, shift[2]], [0, 0, 0, 1]])


def test_a_depth_only_frame_gets_the_drift_correction_of_the_tracked_frame_nearest_in_time(tmp_path):
    poses = [_yaw(10 * i, (0.5 * i, 1.5, 0.0)) for i in range(4)]
    frames = [frame(i, 100.0, depth_only=i == 2, pose=poses[i][:3]) for i in range(4)]
    correction = _yaw(2.0, (0.05, 0.0, -0.03))  # what the bundle adjustment moved the walk by, around frame 1
    placed = [frame(i, 100.0, pose=(correction @ poses[i])[:3]) for i in (0, 1, 3)]
    model = bare_model(placed)
    depth = {f.name: np.ones((9, 16), np.float32) for f in frames}
    out = {d.frame.name: d.world_from_camera for d in depth_frames(SimpleNamespace(scan=SimpleNamespace(frames_dir=tmp_path)), model, frames, depth)}
    assert np.allclose(out["frame_00002.jpg"][:3], (correction @ poses[2])[:3], atol=1e-6)
    assert np.allclose(out["frame_00001.jpg"][:3], (correction @ poses[1])[:3], atol=1e-6)


def test_a_drift_correction_that_scatters_the_depth_maps_is_not_kept(recorded):  # noqa: F811
    """A bundle adjustment gone wrong (single frames moved by decimetres and degrees, as on a
    texture-poor hall with repeating seats) makes the phone's depth maps disagree: the check keeps
    WebXR's poses. Poses as tracked (no correction at all) pass."""
    frames = recorded.frames()
    depths = {f.name: recorded.load_depth(f) for f in frames}
    rng = np.random.default_rng(0)
    scattered = []
    for f in frames:
        pose = _yaw(rng.normal(0, 4.0), rng.normal(0, 0.2, 3)) @ np.vstack([f.world_from_camera, [0, 0, 0, 1]])
        scattered.append(replace(f, world_from_camera=pose[:3]))
    check = _check_correction(bare_model(scattered), frames, depths, XrOptions())
    assert not check["kept"] and check["tracked"] > check["corrected"] + 0.1
    assert _check_correction(bare_model(frames), frames, depths, XrOptions())["kept"]


def test_a_small_depth_only_frame_is_stored_as_the_phone_sends_it(tmp_path):
    """Between keyframes the phone sends its 160 px sharpness copy as the photo with the 160 px
    depth (capture.js): 72 px on the short side on a 20:9 screen. Only depth-only frames may be
    that small (XrLimits.min_depth_only_side); a keyframe needs 360 px."""
    scan = XrScan(tmp_path)
    meta = {"pose": np.eye(4).ravel().tolist(), "intrinsics": {"fx": 125, "fy": 125, "cx": 80, "cy": 60}, "depth_size": [160, 120], "depth_only": True, "between": True}
    jpeg = cv2.imencode(".jpg", np.full((120, 160, 3), 128, np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()
    frame = scan.add_frame(jpeg, meta, np.full((120, 160), 1500, "<u2").tobytes())
    assert frame.depth_only and frame.between and scan.frames()[0].between and (frame.width, frame.height) == (160, 120)
    wide = {**meta, "intrinsics": {"fx": 75, "fy": 75, "cx": 80, "cy": 36}, "depth_size": [160, 72]}
    frame = scan.add_frame(cv2.imencode(".jpg", np.full((72, 160, 3), 128, np.uint8))[1].tobytes(), wide, np.full((72, 160), 1500, "<u2").tobytes())
    assert (frame.width, frame.height) == (160, 72) and frame.depth_only
    with pytest.raises(FrameError, match="frame_too_small|160x120"):
        scan.add_frame(jpeg, {k: v for k, v in meta.items() if k != "depth_size"})  # without depth it is a keyframe: too small
    with pytest.raises(FrameError):
        scan.add_frame(cv2.imencode(".jpg", np.full((40, 90, 3), 128, np.uint8))[1].tobytes(), meta, np.full((120, 160), 1500, "<u2").tobytes())
    photo = cv2.imencode(".jpg", np.full((480, 640, 3), 128, np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 60])[1].tobytes()
    no_depth = scan.add_frame(photo, {k: v for k, v in meta.items() if k != "depth_size"})
    assert not no_depth.depth_only and not no_depth.between  # nothing to fuse: an ordinary frame
    blank = scan.add_frame(photo, {k: v for k, v in meta.items() if k != "between"}, np.full((120, 160), 1500, "<u2").tobytes())
    assert blank.depth_only and not blank.between  # a blank-wall keyframe


@pytest.fixture(scope="module")
def between(recorded, tmp_path_factory):  # noqa: F811
    """The recorded walk with two of every three frames sent as depth-only frames between keyframes."""
    scan = XrScan(tmp_path_factory.mktemp("between") / "scan")
    shutil.copytree(recorded.root, scan.root)
    for i, frame in enumerate(scan.frames()):
        if i % 3:
            path = scan.xr_dir / f"{frame.name[:-4]}.json"
            path.write_text(json.dumps({**json.loads(path.read_text()), "depth_only": True, "between": True}))
    return scan


def test_depth_only_frames_between_keyframes_are_fused_but_not_matched(between):
    _, info = reconstruct_xr_scan(between)
    assert info.num_frames == NUM_FRAMES and info.num_depth_only == NUM_FRAMES * 2 // 3
    cameras = json.loads((between.root / "cameras.json").read_text())["cameras"]
    assert sorted(c["name"] for c in cameras) == [f.name for f in between.frames() if not f.depth_only]
    assert info.num_sparse_points > 0 and info.num_depth_points > 0
    points, *_ = in_world(between.root)
    assert np.median(surface_distance(points)) < 0.02


def test_switched_off_only_the_frames_between_keyframes_are_left_out(between, tmp_path):
    """use_depth_frames=False measures fix 2 on its own: the frames between keyframes go, the
    blank-wall keyframes (depth-only too, but not between) stay."""
    scan = XrScan(tmp_path / "scan")
    shutil.copytree(between.root, scan.root)
    blank = [f.name for f in scan.frames() if not f.depth_only][1::5]
    for name in blank:
        path = scan.xr_dir / f"{name[:-4]}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "depth_only": True}))
    options = XrOptions(triangulation=TriangulationOptions(refine_rounds=0))
    _, with_them = reconstruct_xr_scan(scan, options)
    _, without = reconstruct_xr_scan(scan, replace(options, use_depth_frames=False))
    assert with_them.num_frames == NUM_FRAMES and with_them.num_depth_only == NUM_FRAMES * 2 // 3 + len(blank)
    assert without.num_frames == NUM_FRAMES // 3 and without.num_depth_only == len(blank) > 0
    assert with_them.num_depth_points > without.num_depth_points


def test_the_room_map_cleans_the_model_and_reports_coverage(recorded, tmp_path):  # noqa: F811
    scan_dir = tmp_path / "scan"
    shutil.copytree(recorded.root, scan_dir)
    scan = type(recorded)(scan_dir)
    lo, hi = ROOM
    scan.room_map_path.write_text(room_map(tuple(lo), tuple(hi)).model_dump_json())
    _, info = reconstruct_xr_scan(scan)
    assert info.room["source"] == "planes" and info.room["coverage"] > 0.8
    points, *_ = in_world(scan_dir)
    assert len(points) > 5000

    scan.room_map_path.unlink()  # no map sent: nothing cleaned, no coverage
    _, without = reconstruct_xr_scan(scan)
    assert without.room is None


def test_my_scans_counts_every_frame_the_model_is_built_from_and_the_audit_passes(between, tmp_path):
    """status.json's num_registered is "N points from M frames" in My scans and the viewer: an AR
    model is fused from its depth-only frames too, so they count (until 8 Dec 2026 only the
    keyframes that see a triangulated point did: "160 of 321 frames" for a model built from all
    321). The finished scan then holds everything it claims, and its photos line up
    (reconstruction/audit.py)."""
    from models import ReconstructionResult
    from reconstruction.audit import audit_scan
    from reconstruction.xr import load_info, process_xr_scan

    scan = XrScan(tmp_path / "scan")
    shutil.copytree(between.root, scan.root)
    result = process_xr_scan(scan.root, on_progress=lambda progress: None)  # with progress: the final preview is written
    info = load_info(scan.root)
    assert result.status == "ok" and result.num_registered == info.num_frames == NUM_FRAMES
    assert info.num_registered < NUM_FRAMES  # the keyframes with triangulated points alone
    state = {"status": "ok", "result": ReconstructionResult.model_validate(result.model_dump()).model_dump(), "progress": None}
    (scan.root / "status.json").write_text(json.dumps(state))
    audit = audit_scan(scan.root)
    assert not audit.mismatches, [(c.name, c.detail) for c in audit.mismatches]
    assert audit.mode == "AR" and len(audit.cameras) == NUM_FRAMES - NUM_FRAMES * 2 // 3
    assert not audit.misaligned and np.median([c.ncc for c in audit.cameras]) > 0.5
    assert np.median([d.within for d in audit.depth]) > 0.6  # the simulated phone depth (noisy as a phone's) agrees with the model
