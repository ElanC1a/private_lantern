"""The WebXR pipeline (reconstruction/xr/) on the synthetic test room, with simulated tracking.

Run from `backend/`:  python -m pytest reconstruction/tests/test_xr.py -v
Takes about a minute on 16 cores (rendering + SIFT + triangulation, twice).
"""

import json

import cv2
import numpy as np
import pytest

from reconstruction.demo_rooms import _nearest
from reconstruction.scan import FrameError
from reconstruction.xr import XrOptions, XrScan, load_info, process_xr_scan, reconstruct_xr_scan
from reconstruction.xr.capture import colmap_to_webxr, webxr_to_colmap
from reconstruction.xr.pairs import overlapping_pairs
from reconstruction.xr.simulate import DepthError, TrackingError, sensor_depth, track
from reconstruction.xr.triangulate import TriangulationOptions, extract, renumber, triangulate

from .synthetic_room import FURNITURE, ROOM, _Scene, camera_path

NUM_FRAMES = 60
SIZE = (640, 480)
FOCAL = 500.0
BOXES = [ROOM, *FURNITURE]
DRIFT = TrackingError(drift=0.02, yaw_drift_deg_per_m=0.6, focal=0.01, seed=3)
"""Twice the evaluation's default drift, so that correcting it visibly matters."""


def record(directory, num_frames=NUM_FRAMES, error=DRIFT, depth=True) -> XrScan:
    """What the XR page would have uploaded for a walk around the synthetic room."""
    scene = _Scene(FURNITURE, seed=0)
    centres, rotations = camera_path(num_frames)
    tracked_c, tracked_r = track(centres, rotations, error)
    focal = FOCAL * (1 + error.focal)  # the phone reports a slightly wrong lens
    w, h = SIZE
    scan = XrScan(directory)
    for i in range(num_frames):
        rgb = scene.render(centres[i], _rays(w, h, FOCAL) @ rotations[i].T).reshape(h, w, 3)
        ok, jpeg = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 92])
        meta = {
            "pose": colmap_to_webxr(np.c_[tracked_r[i], tracked_c[i]]),
            "intrinsics": {"fx": focal, "fy": focal, "cx": w / 2, "cy": h / 2},
            "time": 500.0 * i,
        }
        mm = None
        if depth:
            dw, dh = 320, 240
            dirs = _rays(dw, dh, FOCAL * dw / w) @ rotations[i].T
            true = _nearest(np.broadcast_to(centres[i], dirs.shape), dirs, BOXES).reshape(dh, dw).astype(np.float32)
            mm = np.round(sensor_depth(true, DepthError(width=160), seed=i) * 1000).astype("<u2")
            meta["depth_size"] = [mm.shape[1], mm.shape[0]]
        scan.add_frame(jpeg.tobytes(), meta, None if mm is None else mm.tobytes())
    return scan


def _rays(w, h, f):
    u, v = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    return np.stack([(u - w / 2) / f, (v - h / 2) / f, np.ones_like(u)], axis=-1).reshape(-1, 3)


def surface_distance(points: np.ndarray) -> np.ndarray:
    lo, hi = ROOM
    best = np.abs(np.minimum(points - lo, hi - points)).min(axis=1)
    for lo, hi in FURNITURE:
        outside = np.linalg.norm(np.maximum(np.maximum(lo - points, points - hi), 0), axis=1)
        best = np.minimum(best, np.where(outside > 0, outside, np.minimum(points - lo, hi - points).min(axis=1)))
    return best


def rigid_fit(src: np.ndarray, dst: np.ndarray):
    """Rotation and shift (no scale) minimising |dst - (R src + t)|: the model must already be in metres."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    u, _, vt = np.linalg.svd((dst - mu_d).T @ (src - mu_s))
    sign = np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    rotation = u @ sign @ vt
    return rotation, mu_d - rotation @ mu_s


def in_world(scan_dir):
    """The model's points and camera centres moved onto the true room by a rigid fit of the camera path."""
    cameras = json.loads((scan_dir / "cameras.json").read_text())["cameras"]
    true_c, _ = camera_path(NUM_FRAMES)
    model_c = np.array([c["position"] for c in cameras])
    truth = np.array([true_c[int(c["name"][6:11])] for c in cameras])
    rotation, shift = rigid_fit(model_c, truth)
    points = np.array(json.loads((scan_dir / "room_model.json").read_text())["points"])
    return points @ rotation.T + shift, model_c @ rotation.T + shift, truth, rotation


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    return record(tmp_path_factory.mktemp("xr") / "scan")


@pytest.fixture(scope="module")
def fixed(recorded):
    """Triangulated from the drifting poses as they are."""
    _, info = reconstruct_xr_scan(recorded, XrOptions(triangulation=TriangulationOptions(refine_rounds=0)))
    return info, *in_world(recorded.root)


@pytest.fixture(scope="module")
def refined(recorded, fixed):
    """The default: triangulated, drift corrected, plus the fused depth; reporting progress as for the API."""
    reports = []
    result = process_xr_scan(recorded.root, on_progress=reports.append)
    assert result.status == "ok", result.error
    return (result, reports), load_info(recorded.root), *in_world(recorded.root)


# --- storage -------------------------------------------------------------------------------------


def test_webxr_poses_turn_into_colmap_cameras():
    # A WebXR camera 1.5 m up, turned 90 degrees to the left: it looks down -x, its up is +y.
    c, s = np.cos(np.pi / 2), np.sin(np.pi / 2)
    world_from_view = np.array([[c, 0, s, 0.3], [0, 1, 0, 1.5], [-s, 0, c, -2.0], [0, 0, 0, 1]])
    pose = webxr_to_colmap(world_from_view.T.ravel().tolist())  # column-major, as WebXR hands it out
    np.testing.assert_allclose(pose[:, 3], [0.3, 1.5, -2.0])
    np.testing.assert_allclose(pose[:, 2], [-1, 0, 0], atol=1e-12)  # COLMAP forward = WebXR -z
    np.testing.assert_allclose(pose[:, 1], [0, -1, 0], atol=1e-12)  # COLMAP down = WebXR -y
    np.testing.assert_allclose(webxr_to_colmap(colmap_to_webxr(pose)), pose)


def test_frames_keep_pose_lens_and_depth(tmp_path):
    scan = XrScan(tmp_path)
    image = np.random.default_rng(0).integers(0, 255, (1080, 1920, 3), np.uint8)
    pose = np.eye(4)
    pose[:3, 3] = [1, 2, 3]
    depth = np.full((90, 160), 1500, "<u2")
    meta = {"pose": pose.T.ravel().tolist(), "intrinsics": {"fx": 1500, "fy": 1500, "cx": 960, "cy": 540}, "depth_size": [160, 90]}
    frame = scan.add_frame(cv2.imencode(".jpg", image)[1].tobytes(), meta, depth.tobytes())

    assert (frame.width, frame.height) == (1280, 720)  # stored like every frame, at most 1280 px
    assert frame.focal == pytest.approx((1000, 1000)) and frame.principal_point == pytest.approx((640, 360))
    [loaded] = scan.frames()
    np.testing.assert_allclose(loaded.centre, [1, 2, 3])
    np.testing.assert_allclose(scan.load_depth(loaded), 1.5)
    assert scan.scan.frame_names() == [frame.name]  # the classic pipeline sees the same frame
    assert (scan.scan.frames_dir / "frame_00000.json").is_file()


def test_portrait_frames_as_the_phone_sends_them_are_kept(tmp_path):
    """A phone held upright: the page sizes photo and depth by their long side (capture.js), so a
    1080 x 2400 camera gives a 576 x 1280 photo and 72 x 160 depth. (Sized by width, the depth was
    160 x 356, over the 320 limit, and every keyframe of a portrait scan was rejected.)"""
    scan = XrScan(tmp_path)
    image = np.random.default_rng(0).integers(0, 255, (1280, 576, 3), np.uint8)
    depth = np.full((160, 72), 2000, "<u2")
    meta = {"pose": np.eye(4).ravel().tolist(), "intrinsics": {"fx": 460, "fy": 460, "cx": 288, "cy": 640}, "depth_size": [72, 160]}
    frame = scan.add_frame(cv2.imencode(".jpg", image)[1].tobytes(), meta, depth.tobytes())

    assert (frame.width, frame.height, frame.depth_size) == (576, 1280, (72, 160))
    np.testing.assert_allclose(scan.load_depth(frame), 2.0)


@pytest.mark.parametrize(
    "meta, depth",
    [
        ({"intrinsics": {"fx": 500, "fy": 500, "cx": 320, "cy": 240}}, None),  # no pose
        ({"pose": (2 * np.eye(4)).ravel().tolist(), "intrinsics": {"fx": 500, "fy": 500, "cx": 320, "cy": 240}}, None),  # not a rotation
        ({"pose": np.eye(4).ravel().tolist(), "intrinsics": {"fx": 500}}, None),
        ({"pose": np.eye(4).ravel().tolist(), "intrinsics": {"fx": 500, "fy": 500, "cx": 320, "cy": 240}, "depth_size": [160, 90]}, b"\0" * 10),
    ],
)
def test_frames_without_a_usable_pose_lens_or_depth_are_rejected(tmp_path, meta, depth):
    image = cv2.imencode(".jpg", np.zeros((480, 640, 3), np.uint8))[1].tobytes()
    with pytest.raises(FrameError) as error:
        XrScan(tmp_path).add_frame(image, meta, depth)
    assert error.value.error.code == "invalid_metadata"
    assert XrScan(tmp_path).scan.frame_names() == []


# --- pairs ---------------------------------------------------------------------------------------


def test_pairs_close_the_loop_without_matching_everything(recorded):
    frames = recorded.frames()
    pairs = set(overlapping_pairs(frames))
    assert (0, NUM_FRAMES - 1) in pairs  # the end of the walk meets its start
    assert (0, 1) in pairs
    assert (0, NUM_FRAMES // 2) not in pairs  # looking the opposite way
    assert len(pairs) < 0.4 * NUM_FRAMES * (NUM_FRAMES - 1) / 2


# --- reconstruction ------------------------------------------------------------------------------


def test_every_frame_is_used_and_the_outputs_are_those_of_the_classic_pipeline(refined, recorded):
    (result, reports), info, *_ = refined
    assert result.num_registered == NUM_FRAMES
    stages = [r.stage for r in reports]
    assert stages[0] == "features" and stages[-1] == "finishing" and "matching" in stages and "mapping" in stages
    assert reports[-1].preview.source == "final" and reports[-1].preview.num_points == result.num_points
    # Before any COLMAP work: the phone's own cameras and depth, so the page has a model to show at once.
    first = next(r for r in reports if r.preview is not None)
    assert first.stage == "features" and first.preview.source == "live"
    assert first.preview.num_frames == NUM_FRAMES and first.preview.num_points > 1000
    for name in ("model", "photos"):
        assert (recorded.root / name).is_dir()
    for name in ("points.ply", "room_model.json", "cameras.json", "preview/points.bin", "model_info.json"):
        assert (recorded.root / name).is_file()
    assert info.units == "metres" and info.num_depth_points > 0 and info.num_sparse_points > 0


def test_model_is_in_metres_and_upright_without_any_scale_fit(refined):
    _, info, points, centres, truth, rotation = refined
    assert np.sqrt(np.mean(np.sum((centres - truth) ** 2, axis=1))) < 0.03, "camera path off by more than 3 cm after a rigid fit"
    # +y of the model is up in the room: the rigid fit had to turn only about the vertical.
    assert np.degrees(np.arccos(np.clip(rotation[1, 1], -1, 1))) < 1.5
    # The room is 5 m (x) by 4 m (z); the model says how big it is (the ceiling is barely filmed).
    np.testing.assert_allclose(sorted([info.extent[0], info.extent[2]]), [4.0, 5.0], atol=0.25)


def test_points_lie_on_the_room_surfaces(refined, recorded):
    _, _, points, *_ = refined
    model = json.loads((recorded.root / "room_model.json").read_text())
    tiers, errors = np.array(model["point_tiers"]), np.array(model["point_errors"])
    assert len(tiers) == len(errors) == len(points) and (errors > 0).all()
    ply = (recorded.root / "points.ply").read_bytes()
    header = ply[: ply.index(b"end_header\n")].decode()
    assert f"element vertex {len(points)}" in header and "property float error\nproperty uchar tier" in header
    distance = surface_distance(points)
    core = tiers == 0
    assert np.median(distance[core]) < 0.02, f"median point is {np.median(distance[core]):.3f} m from any surface"
    assert np.mean(distance[core] < 0.1) > 0.95
    assert np.mean(distance[core] <= 2 * errors[core]) > 0.9  # the errors say how far off they are
    # This room has no holes to fill: the gap and last-resort tiers (xr/depth.py) add next to nothing.
    assert np.mean(~core) < 0.02 and np.mean(distance < 0.1) > 0.95


def test_drift_correction_beats_the_tracked_poses(fixed, refined):
    _, _, fixed_centres, truth, _ = fixed
    _, _, _, refined_centres, _, _ = refined
    def error(centres):  # after the best similarity fit: the shape of the path, not WebXR's scale error
        scale, rotation, shift = umeyama(centres, truth)
        return np.sqrt(np.mean(np.sum((scale * centres @ rotation.T + shift - truth) ** 2, axis=1)))

    assert error(refined_centres) < 0.5 * error(fixed_centres)


def test_drift_correction_is_the_same_every_run(recorded, tmp_path):
    # COLMAP numbers images in the order its threads finish them; with the numbers, multi-threaded
    # matching and bundle adjustment, the same scan gave a different correction every run (stuz2
    # f7bd1155: 17 to 109 cm). Here: one run on one thread; one on four whose database was filled
    # out of order, as by several threads (or the frames as they arrived).
    frames = recorded.frames()
    models = []
    for name, threads, scramble in (("one", 1, False), ("four", 4, True)):
        work = tmp_path / name
        work.mkdir()
        options = TriangulationOptions(num_threads=threads)
        if scramble:
            extract(work / "database.db", recorded.scan.frames_dir, frames, options, None)
            renumber(work / "database.db", {i: len(frames) + 1 - i for i in range(1, len(frames) + 1)})
        models.append(triangulate(frames, recorded.scan.frames_dir, work, options))
    poses = [{i.name: i.cam_from_world().matrix() for i in m.images.values()} for m in models]
    assert poses[0].keys() == poses[1].keys() and all(np.array_equal(poses[0][n], poses[1][n]) for n in poses[0])
    points = [np.array(sorted(tuple(p.xyz) for p in m.points3D.values())) for m in models]
    assert len(points[0]) > 1000 and np.array_equal(points[0], points[1])
    names = {i.image_id: i.name for i in models[1].images.values()}
    assert [names[k] for k in sorted(names)] == sorted(names.values())  # numbered in name order


def test_too_few_frames_is_incomplete(tmp_path):
    scan = record(tmp_path / "short", num_frames=8, depth=False)
    result = process_xr_scan(scan.root)
    assert result.status == "incomplete" and result.error.code == "too_few_frames"


def umeyama(src: np.ndarray, dst: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Similarity transform minimising |dst - (s R src + t)|."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    xs, xd = src - mu_s, dst - mu_d
    u, d, vt = np.linalg.svd(xd.T @ xs / len(src))
    sign = np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    rotation = u @ sign @ vt
    scale = np.trace(np.diag(d) @ sign) / xs.var(0).sum()
    return float(scale), rotation, mu_d - scale * rotation @ mu_s
