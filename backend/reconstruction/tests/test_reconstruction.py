"""End-to-end test on a synthetic room with known geometry.

Run from `backend/`:  python -m pytest reconstruction/tests -v
Takes about 1.5 minutes on 16 cores (rendering + COLMAP).
"""

import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pycolmap
import pytest

from reconstruction import Options, Scan, decode_preview, load_preview_info, preview_file, process_scan, reconstruct_scan, reconstruct_video
from reconstruction.pointcloud import _voxel_thin, extract_cloud
from reconstruction.preview import Preview, Progress, encode_preview, yaw_similarity
from reconstruction.frames import FrameOptions, VideoInfo, VideoRequirementError, check_video, extract_keyframes, frame_name
from reconstruction.scan import FrameLimits
from reconstruction.video import VideoRules
from reconstruction.sfm import SfmOptions

from .synthetic_room import ROOM, render_video

NUM_FRAMES = 120  # fewer than FrameOptions.max_frames, so keyframe i is video frame i


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    return render_video(tmp_path_factory.mktemp("video") / "room.mp4", num_frames=NUM_FRAMES)


@pytest.fixture(scope="module")
def work(tmp_path_factory):
    return tmp_path_factory.mktemp("work")


@pytest.fixture(scope="module")
def result(video, work):
    model = reconstruct_video(video.path, work)
    return model, pycolmap.Reconstruction(work / "model")


def umeyama(src: np.ndarray, dst: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Similarity (s, R, t) minimising |dst - (s R src + t)|."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    xs, xd = src - mu_s, dst - mu_d
    u, d, vt = np.linalg.svd(xd.T @ xs / len(src))
    sign = np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    rotation = u @ sign @ vt
    scale = np.trace(np.diag(d) @ sign) / xs.var(0).sum()
    return scale, rotation, mu_d - scale * rotation @ mu_s


def align_to_truth(reconstruction, video) -> tuple[float, np.ndarray, np.ndarray, float]:
    """Similarity from model to ground-truth metres, fitted on camera centres, and its RMS error."""
    estimated, truth = [], []
    for image in reconstruction.images.values():
        if image.has_pose:
            index = int(image.name.removeprefix("frame_").removesuffix(".jpg"))
            estimated.append(image.projection_center())
            truth.append(video.camera_centers[index])
    estimated, truth = np.array(estimated), np.array(truth)
    scale, rotation, translation = umeyama(estimated, truth)
    aligned = scale * estimated @ rotation.T + translation
    rmse = float(np.sqrt(np.mean(np.sum((aligned - truth) ** 2, axis=1))))
    return scale, rotation, translation, rmse


def test_keyframes_are_capped_and_ordered(video, tmp_path):
    names = extract_keyframes(video.path, tmp_path, FrameOptions(max_frames=20))
    assert names == [frame_name(i) for i in range(20)]
    assert all((tmp_path / n).is_file() for n in names)


def test_all_frames_registered(result):
    _, reconstruction = result
    assert reconstruction.num_reg_images() >= 0.9 * NUM_FRAMES


def test_camera_path_matches_ground_truth(result, video):
    _, reconstruction = result
    _, rotation, _, rmse = align_to_truth(reconstruction, video)
    assert rmse < 0.03, f"camera path off by {rmse:.3f} m RMS (path radius 0.8 m)"

    # Upright: the model's +y must map to the true up direction.
    up_in_truth = rotation @ np.array([0.0, 1.0, 0.0])
    angle = np.degrees(np.arccos(np.clip(up_in_truth[1], -1, 1)))
    assert angle < 5, f"model is tilted by {angle:.1f} degrees"


def test_points_lie_on_room_surfaces(result, video):
    model, reconstruction = result
    assert len(model.points) > 1000
    scale, rotation, translation, _ = align_to_truth(reconstruction, video)
    points = scale * np.array(model.points) @ rotation.T + translation

    def distance_to_box(p, lo, hi, inside):
        if inside:  # room: distance to the nearest wall from inside
            return np.minimum(p - lo, hi - p).min(axis=1)
        outside = np.maximum(np.maximum(lo - p, p - hi), 0)
        return np.where(np.all((p > lo) & (p < hi), axis=1), np.minimum(p - lo, hi - p).min(axis=1), np.linalg.norm(outside, axis=1))

    distance = np.abs(distance_to_box(points, *ROOM, inside=True))
    for lo, hi in video.furniture:
        distance = np.minimum(distance, distance_to_box(points, lo, hi, inside=False))
    assert np.median(distance) < 0.02, f"median point is {np.median(distance):.3f} m from any surface"
    assert np.mean(distance < 0.1) > 0.95


def _scan_from_video(video, directory: Path, num_frames: int) -> Scan:
    keyframes = directory / "keyframes"
    names = extract_keyframes(video.path, keyframes, FrameOptions(max_frames=num_frames))
    scan = Scan(directory / "scan")
    for name in names:
        scan.add_frame((keyframes / name).read_bytes())
    return scan


def test_lens_from_the_live_model_saves_the_second_mapping_pass(video, tmp_path):
    # 40 frames: too few for the subset estimate, so the first scan starts from the default guess.
    first = _scan_from_video(video, tmp_path / "first", 40)
    progress = Progress(first, None)
    reconstruct_scan(first, progress=progress)
    focal = next(iter(pycolmap.Reconstruction(first.model_dir).cameras.values())).mean_focal_length()
    assert progress.mapping_passes >= 2, "the default guess should be off enough to need a second pass"
    assert "lens" not in progress.timings

    # The same frames recorded live: the live model's camera is where mapping starts.
    second = _scan_from_video(video, tmp_path / "second", 40)
    shutil.copytree(first.model_dir, second.live_dir / "sparse" / "0")
    progress = Progress(second, None)
    reconstruct_scan(second, progress=progress)
    assert progress.mapping_passes == 1
    reused = next(iter(pycolmap.Reconstruction(second.model_dir).cameras.values())).mean_focal_length()
    assert reused == pytest.approx(focal, rel=0.01)


def test_lens_estimate_on_a_subset_saves_the_second_pass(result, work):
    # The module's 120-frame run has no live model, so it estimated the lens with one quick pass
    # on every second frame first. The accuracy tests above check that model; here: one full
    # pass was enough.
    sparse = work / "sparse"
    assert (sparse / "lens").is_dir()
    assert (sparse / "pass1").is_dir() and not (sparse / "pass2").exists()


def test_a_video_splits_into_frames(video, tmp_path):
    # What the API's video upload calls; the Upload mode sends as many frames itself.
    scan = Scan(tmp_path / "scan")
    frames = scan.add_video(video.path)
    assert 40 <= len(frames) <= 60 and len(frames) == len(scan.frame_names())  # 12 s: up to 60 (5 per second), repeated views dropped
    assert all(f.sharpness > 0 for f in scan.frames())
    assert len(Scan(tmp_path / "capped").add_video(video.path, limits=FrameLimits(max_frames=10))) == 10
    with pytest.raises(VideoRequirementError, match="at least 20s"):
        Scan(tmp_path / "short").add_video(video.path, rules=VideoRules(min_seconds=20))


def test_long_scans_are_mapped_from_their_sharpest_frames(video, tmp_path):
    scan = Scan(tmp_path / "scan")
    scan.add_video(video.path, rules=VideoRules(frames_per_second=10))  # every frame: 120
    options = Options(sfm=SfmOptions(max_mapped_frames=40))
    result = process_scan(scan.root, options)
    assert result.status == "ok", result.error
    assert result.num_frames == 120 and 36 <= result.num_registered <= 40
    assert len(pycolmap.Reconstruction(scan.model_dir).images) <= 40


def test_progress_times_each_stage():
    progress = Progress(Scan(Path("/nonexistent")), None)
    progress.stage("features", "a")
    progress.stage("features", "b")  # same stage: one entry
    progress.stage("mapping", "c", timer="lens")
    progress.stage("mapping", "d")
    timings = progress.finish()
    assert list(timings) == ["features", "lens", "mapping"]
    assert progress.finish() == timings  # stopping twice changes nothing


def test_process_scan_from_uploaded_frames(video, tmp_path):
    # Small and fast: the frame-upload path end to end, as the API drives it.
    keyframes = tmp_path / "keyframes"
    names = extract_keyframes(video.path, keyframes, FrameOptions(max_frames=40))
    scan = Scan(tmp_path / "scan")
    for name in names:
        scan.add_frame((keyframes / name).read_bytes(), heading=0.0)

    result = process_scan(scan.root)
    assert result.status == "ok", result.error
    assert result.error is None
    assert result.num_frames == 40 and result.num_registered >= 36
    assert len(scan.load_model().points) == result.num_points > 500


def test_previews_fill_in_step_by_step_and_line_up(video, tmp_path):
    keyframes = tmp_path / "keyframes"
    names = extract_keyframes(video.path, keyframes, FrameOptions(max_frames=40))
    scan = Scan(tmp_path / "scan")
    for name in names:
        scan.add_frame((keyframes / name).read_bytes())

    reports, previews = [], {}

    def on_progress(progress):
        reports.append(progress)
        if progress.preview and progress.preview.version not in previews:
            # Read it the way a client would, while processing is still going on.
            previews[progress.preview.version] = (progress.preview, decode_preview(preview_file(scan).read_bytes()))

    result = process_scan(scan.root, on_progress=on_progress)
    assert result.status == "ok", result.error

    stages = [r.stage for r in reports]
    assert stages[0] == "features" and stages[-1] == "finishing"
    assert sorted(set(stages), key=stages.index) == ["features", "matching", "mapping", "finishing"]  # in this order
    assert [r.done for r in reports if r.stage == "features"][-1] == 32  # batches of 16

    versions = list(previews)
    assert versions == list(range(1, len(versions) + 1))
    infos = [info for info, _ in previews.values()]
    assert [i.source for i in infos[:3]] == ["cameras", "refined", "points"]  # a full model long before the end
    assert infos[-1].source == "final" and infos[-1].num_points == result.num_points
    assert load_preview_info(scan) == infos[-1]

    for info, preview in previews.values():
        assert preview.version == info.version
        assert len(preview.points) == info.num_points and len(preview.cameras) == info.num_frames >= 36
    final = previews[versions[-1]][1]
    assert final.colors.any() and final.normals is not None  # the final one has colours and normals
    assert all(p.normals is None for _, p in list(previews.values())[:-1])

    # The final preview holds the model's points in the same order, only turned, scaled and
    # shifted into the preview frame: that is how the viewer pairs colours with the model.
    points = np.array(scan.load_model().points)
    scale, rotation, shift = yaw_similarity(points, final.points)
    np.testing.assert_allclose(scale * points @ rotation.T + shift, final.points, atol=1e-3 * np.ptp(points))

    # One frame for all previews: the camera path does not jump between them.
    first, last = previews[1][1].cameras, previews[versions[-1]][1].cameras
    extent = np.ptp(first, axis=0).max()
    assert np.linalg.norm(np.median(first, 0) - np.median(last, 0)) < 0.05 * extent
    assert np.ptp(last, axis=0).max() == pytest.approx(extent, rel=0.1)
    assert np.ptp(last[:, 1]) < 0.2 * extent  # still upright: the camera moved at one height

    # A scan recorded live starts with the live service's rough model, in the same frame.
    shutil.copytree(scan.model_dir, scan.live_dir / "sparse" / "0")
    live = []
    Progress(scan, live.append).live_model()
    assert not live  # nothing reported before the first stage
    progress = Progress(scan, live.append)
    progress.stage("features", "starting")
    progress.live_model()
    assert live[-1].preview.source == "live" and live[-1].preview.version == versions[-1] + 2


def test_normals_face_into_the_room_along_its_surfaces(result, video, work):
    model, reconstruction = result
    cloud = extract_cloud(reconstruction, work / "frames")
    as_set = lambda xyz: np.asarray(xyz)[np.lexsort(np.asarray(xyz).T)]  # the model read back from disk lists them in another order
    np.testing.assert_allclose(as_set(cloud.xyz), as_set(model.points))
    scale, rotation, translation, _ = align_to_truth(reconstruction, video)
    normals = cloud.normals @ rotation.T
    np.testing.assert_allclose(np.linalg.norm(normals, axis=1), 1, atol=1e-5)
    assert np.mean(np.abs(normals).max(axis=1) > 0.9) > 0.7  # the room is a box: walls, floor, furniture faces

    # Walls are seen from inside: their normals point into the room.
    points = scale * cloud.xyz @ rotation.T + translation
    lo, hi = ROOM
    on_wall = np.minimum(np.abs(points[:, [0, 2]] - lo[[0, 2]]), np.abs(points[:, [0, 2]] - hi[[0, 2]])).min(axis=1) < 0.05
    assert on_wall.sum() > 200
    horizontal = normals[on_wall][:, [0, 2]]
    agree = np.einsum("ni,ni->n", horizontal, -points[on_wall][:, [0, 2]]) > 0  # the room is centred on x = z = 0
    assert agree.mean() > 0.9


def test_point_colours_ignore_one_odd_frame(result, work, tmp_path):
    _, reconstruction = result
    clean = extract_cloud(reconstruction, work / "frames")
    shutil.copytree(work / "frames", tmp_path / "frames")
    image = next(i for i in reconstruction.images.values() if i.has_pose)
    odd = cv2.imread(str(tmp_path / "frames" / image.name))
    odd[:] = (0, 0, 255)  # one frame all red: a reflection, or someone walking by
    cv2.imwrite(str(tmp_path / "frames" / image.name), odd)
    tinted = extract_cloud(reconstruction, tmp_path / "frames")

    seen = np.array([any(e.image_id == image.image_id for e in reconstruction.points3D[i].track.elements) for i in _ids(reconstruction, clean)])
    assert seen.sum() > 50
    change = np.abs(tinted.rgb[seen].astype(int) - clean.rgb[seen]).mean()
    assert change < 8, f"colours moved by {change:.1f} on average"


def _ids(reconstruction, cloud) -> list[int]:
    """Point ids of the cloud's points, by position."""
    by_position = {tuple(np.round(p.xyz, 6)): point_id for point_id, p in reconstruction.points3D.items()}
    return [by_position[tuple(np.round(xyz, 6))] for xyz in cloud.xyz]


def test_photos_show_the_room_from_where_they_were_taken(result, work):
    _, reconstruction = result
    scan = Scan(work)
    cameras = json.loads(scan.cameras_path.read_text())["cameras"]
    placed = {i.name: i for i in reconstruction.images.values() if i.has_pose}
    assert [c["name"] for c in cameras] == sorted(placed)

    errors = []
    for camera in cameras[::10]:
        photo = cv2.imread(str(scan.photos_dir / camera["name"]))
        assert photo.shape[:2] == (camera["height"], camera["width"]) and max(photo.shape[:2]) == 640
        image = placed[camera["name"]]
        np.testing.assert_allclose(camera["position"], image.projection_center(), atol=1e-4)
        # Project the points this frame sees with the JSON alone: they land where COLMAP saw them.
        scale = camera["width"] / reconstruction.cameras[image.camera_id].width
        R, position = np.array(camera["rotation"]), np.array(camera["position"])
        for point2D in image.points2D:
            if not point2D.has_point3D():
                continue
            local = R.T @ (reconstruction.points3D[point2D.point3D_id].xyz - position)
            pixel = np.array(camera["focal"]) * local[:2] / local[2] + camera["principal_point"]
            errors.append(np.linalg.norm(pixel - point2D.xy * scale))
    assert len(errors) > 500
    assert np.median(errors) < 1.5, f"median {np.median(errors):.2f} px"


def test_thinning_keeps_close_to_the_cap_evenly():
    rng = np.random.default_rng(0)
    wall = np.c_[rng.uniform(0, 6, 150_000), rng.uniform(0, 3, 150_000), np.zeros(150_000)]
    keep = _voxel_thin(wall, 50_000)
    assert 0.9 * 50_000 <= len(keep) <= 50_000 and len(np.unique(keep)) == len(keep)
    left = (wall[keep, 0] < 3).mean()
    assert 0.45 < left < 0.55  # evenly over the wall
    assert len(_voxel_thin(wall[:100], 1000)) == 100
    assert len(_voxel_thin(np.zeros((50, 3)), 10)) == 1


def test_preview_file_round_trip():
    rng = np.random.default_rng(0)
    preview = Preview(7, rng.normal(size=(5, 3)).astype(np.float32), rng.integers(0, 255, (5, 3), dtype=np.uint8), rng.normal(size=(2, 3)).astype(np.float32))
    data = encode_preview(preview)
    assert data[:4] == b"LPV1" and len(data) == 16 + 5 * 12 + 2 * 12 + 5 * 3
    back = decode_preview(data)
    assert back.version == 7
    np.testing.assert_array_equal(back.points, preview.points)
    np.testing.assert_array_equal(back.colors, preview.colors)
    np.testing.assert_array_equal(back.cameras, preview.cameras)
    assert back.normals is None

    normals = rng.normal(size=(5, 3))
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    data = encode_preview(Preview(7, preview.points, preview.colors, preview.cameras, normals))
    assert len(data) == 16 + 5 * 12 + 2 * 12 + 5 * 3 + 5 * 3  # int8 normals after the colours
    np.testing.assert_allclose(decode_preview(data).normals, normals, atol=1 / 127)


def test_yaw_similarity_recovers_a_turn_scale_and_shift():
    src = np.random.default_rng(1).normal(size=(30, 3))
    angle = np.radians(130)
    rotation = np.array([[np.cos(angle), 0, -np.sin(angle)], [0, 1, 0], [np.sin(angle), 0, np.cos(angle)]])
    dst = 2.5 * src @ rotation.T + [1.0, -2.0, 3.0]
    scale, fitted, shift = yaw_similarity(src, dst)
    assert scale == pytest.approx(2.5)
    np.testing.assert_allclose(fitted, rotation, atol=1e-9)
    np.testing.assert_allclose(shift, [1.0, -2.0, 3.0], atol=1e-9)


def test_scan_with_too_few_frames_is_incomplete(video, tmp_path):
    keyframes = tmp_path / "keyframes"
    names = extract_keyframes(video.path, keyframes, FrameOptions(max_frames=5))
    scan = Scan(tmp_path / "scan")
    for name in names:
        scan.add_frame((keyframes / name).read_bytes())

    result = process_scan(scan.root)
    assert result.status == "incomplete"
    assert result.error.code == "too_few_frames"


@pytest.mark.parametrize(
    ("info", "message"),
    [
        (VideoInfo(width=640, height=360, fps=30, num_frames=900), "at least 480p"),
        (VideoInfo(width=1920, height=1080, fps=30, num_frames=90), "at least 10s"),
        (VideoInfo(width=1920, height=1080, fps=30, num_frames=30 * 600), "under 5 minutes"),
        (VideoInfo(width=1920, height=1080, fps=30, num_frames=0), "no frames"),
    ],
)
def test_video_requirements(info, message):
    with pytest.raises(VideoRequirementError, match=message):
        check_video(info)


def test_rejects_non_video(tmp_path):
    (tmp_path / "video.mp4").write_bytes(b"not a video")
    with pytest.raises(VideoRequirementError):
        reconstruct_video(tmp_path / "video.mp4", tmp_path / "out")
