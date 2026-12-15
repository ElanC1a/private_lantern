"""reconstruction/audit.py on small scans made here: a box room with smoothly coloured walls, its
points, and photos rendered exactly from cameras.json (photos.py's convention). Each test breaks
one thing the way a bug would (mirrored photos, names off by one, a missing photo, a stale
preview, ...) and checks that the audit finds it and nothing else."""

import json
import shutil

import cv2
import numpy as np
import pytest

from reconstruction import _write_ply
from reconstruction.audit import audit_scan, find_scans, project, read_ply
from reconstruction.preview import Preview, encode_preview

SIZE = np.array([4.0, 2.5, 4.0])  # x, y (up), z; floor at y = 0, centred on x = z = 0
W, H, F = 160, 120, 110.0
NUM_CAMERAS = 8


def colour(p: np.ndarray) -> np.ndarray:
    """A smooth colour field over the room (uint8 RGB per point)."""
    rng = np.random.default_rng(3)
    out = np.zeros((len(p), 3))
    for channel in range(3):
        for _ in range(3):
            direction = rng.normal(size=3)
            out[:, channel] += np.sin(p @ (direction / np.linalg.norm(direction)) * rng.uniform(3, 7) + rng.uniform(0, 6))
    return np.clip(128 + 40 * out, 0, 255).astype(np.uint8)


def room_points(step: float = 0.04) -> np.ndarray:
    lo, hi = np.array([-2.0, 0.0, -2.0]), np.array([2.0, 2.5, 2.0])
    points = []
    for axis in range(3):
        a, b = [k for k in range(3) if k != axis]
        ga, gb = np.meshgrid(np.arange(lo[a], hi[a], step), np.arange(lo[b], hi[b], step))
        for side in (lo[axis], hi[axis]):
            face = np.zeros((ga.size, 3))
            face[:, axis], face[:, a], face[:, b] = side, ga.ravel(), gb.ravel()
            points.append(face)
    return np.concatenate(points)


def cameras() -> list[dict]:
    out = []
    for i in range(NUM_CAMERAS):
        yaw = 2 * np.pi * i / NUM_CAMERAS
        forward = np.array([np.sin(yaw), -0.15, np.cos(yaw)])
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, [0, 1, 0])
        right /= np.linalg.norm(right)
        down = np.cross(forward, right)
        out.append({"name": f"frame_{i:05d}.jpg", "position": [0.3, 1.3, -0.2], "rotation": np.stack([right, down, forward], 1).tolist(),
                    "width": W, "height": H, "focal": [F, F], "principal_point": [W / 2, H / 2]})
    return out


def render(camera: dict) -> np.ndarray:
    """The room as camera sees it (BGR): a ray through every pixel centre to the box's walls."""
    u, v = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    rays = np.stack([(u - camera["principal_point"][0]) / camera["focal"][0], (v - camera["principal_point"][1]) / camera["focal"][1], np.ones_like(u)], -1)
    dirs = rays.reshape(-1, 3) @ np.asarray(camera["rotation"]).T
    origin = np.asarray(camera["position"])
    lo, hi = np.array([-2.0, 0.0, -2.0]), np.array([2.0, 2.5, 2.0])
    with np.errstate(divide="ignore"):
        t = np.max([(lo - origin) / dirs, (hi - origin) / dirs], axis=0).min(1)
    return colour(origin + dirs * t[:, None]).reshape(H, W, 3)[:, :, ::-1]


def make_scan(root, mode: str = "Upload"):
    """An ok scan as the API keeps it (status.json, frames, model, ply, preview, cameras, photos)."""
    root.mkdir(parents=True)
    xyz = room_points()
    rgb = colour(xyz)
    cams = cameras()
    (root / "frames").mkdir()
    (root / "photos").mkdir()
    for camera in cams:
        image = render(camera)
        cv2.imwrite(str(root / "frames" / camera["name"]), cv2.resize(image, (2 * W, 2 * H), interpolation=cv2.INTER_LINEAR), [cv2.IMWRITE_JPEG_QUALITY, 95])
        cv2.imwrite(str(root / "photos" / camera["name"]), image, [cv2.IMWRITE_JPEG_QUALITY, 95])
    (root / "cameras.json").write_text(json.dumps({"cameras": cams}))
    (root / "room_model.json").write_text(json.dumps({"points": xyz.tolist()}))
    _write_ply(root / "points.ply", xyz, rgb, np.zeros_like(xyz))
    (root / "preview").mkdir()
    turned = xyz[:, [2, 1, 0]] * [1, 1, -1] * 2.0  # the preview's own frame: a turn and a scale
    (root / "preview" / "points.bin").write_bytes(encode_preview(Preview(3, turned, rgb, np.zeros((len(cams), 3)), None)))
    (root / "preview" / "info.json").write_text(json.dumps({"version": 3, "source": "final", "num_frames": len(cams), "num_points": len(xyz)}))
    result = {"status": "ok", "error": None, "num_frames": len(cams), "num_registered": len(cams), "num_points": len(xyz)}
    (root / "status.json").write_text(json.dumps({"status": "ok", "result": result, "progress": None}))
    if mode == "Live":
        (root / "live").mkdir()
    return root


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    return make_scan(tmp_path_factory.mktemp("audit") / "good")


@pytest.fixture
def scan(good, tmp_path):
    return shutil.copytree(good, tmp_path / "scan")


def checks(audit) -> dict[str, bool | None]:
    return {c.name: c.ok for c in audit.checks}


def test_a_good_scan_passes_and_every_photo_lines_up(good, tmp_path):
    audit = audit_scan(good, sheets=tmp_path / "sheets")
    assert not audit.mismatches, [(c.name, c.detail) for c in audit.mismatches]
    assert audit.verdict() == "ok"
    assert len(audit.cameras) == NUM_CAMERAS and all(c.ncc > 0.9 and c.shift == (0, 0) for c in audit.cameras)
    assert {"photo orientation", "photo/pose names", "bundle", "preview (colours)", "photos = frames"} <= set(checks(audit))
    assert len(list((tmp_path / "sheets").glob("*.jpg"))) == 2  # the worst and the median camera


def test_projection_is_that_of_photos_py(good):
    camera = cameras()[1]
    point = np.asarray(camera["position"]) + np.asarray(camera["rotation"]) @ [0.2, -0.1, 2.0]
    (u, v), z = project(point[None], camera)[0][0], project(point[None], camera)[1][0]
    assert np.allclose([u, v, z], [F * 0.1 + W / 2, -F * 0.05 + H / 2, 2.0])


def test_mirrored_photos_are_found(scan):
    for path in (scan / "photos").glob("*.jpg"):
        cv2.imwrite(str(path), cv2.imread(str(path))[:, ::-1])
    audit = audit_scan(scan)
    found = checks(audit)
    assert found["photo orientation"] is False and found["photos = frames"] is False
    assert "flipped" in next(c.detail for c in audit.checks if c.name == "photos = frames")
    assert len(audit.misaligned) == NUM_CAMERAS


def test_photos_and_poses_off_by_one_are_found(scan):
    data = json.loads((scan / "cameras.json").read_text())
    names = [c["name"] for c in data["cameras"]]
    for camera, name in zip(data["cameras"], names[1:] + names[:1]):  # each pose gets the next frame's photo
        camera["name"] = name
    data["cameras"].sort(key=lambda c: c["name"])
    (scan / "cameras.json").write_text(json.dumps(data))
    audit = audit_scan(scan)
    assert checks(audit)["photo/pose names"] is False
    assert all(c.problem() for c in audit.cameras)


def test_a_photo_of_the_wrong_size_or_missing_is_a_wrong_claim(scan):
    first, second = sorted((scan / "photos").glob("*.jpg"))[:2]
    cv2.imwrite(str(first), cv2.resize(cv2.imread(str(first)), (W // 2, H // 2)))  # intrinsics no longer scaled to it
    second.unlink()
    found = checks(audit_scan(scan))
    assert found["photos = frames"] is False and found["cameras.json"] is False


def test_counts_and_per_point_lists_must_match_the_model(scan):
    state = json.loads((scan / "status.json").read_text())
    state["result"]["num_points"] += 1
    (scan / "status.json").write_text(json.dumps(state))
    model = json.loads((scan / "room_model.json").read_text())
    model["point_tiers"] = [0] * (len(model["points"]) - 3)
    (scan / "room_model.json").write_text(json.dumps(model))
    found = checks(audit_scan(scan))
    assert found["points"] is False and found["point_tiers"] is False


def test_a_preview_of_other_points_leaves_the_viewer_without_colours(scan):
    data = (scan / "preview" / "points.bin").read_bytes()
    (scan / "preview" / "points.bin").write_bytes(encode_preview(Preview(3, np.zeros((10, 3)), np.zeros((10, 3), np.uint8), np.zeros((1, 3)))))
    assert checks(audit_scan(scan))["preview (colours)"] is False
    assert len(data) > 0


def test_a_camera_far_off_its_pose_is_misaligned_not_the_others(scan):
    data = json.loads((scan / "cameras.json").read_text())
    turned = np.asarray(data["cameras"][3]["rotation"])
    angle = np.radians(6)
    yaw = np.array([[np.cos(angle), 0, np.sin(angle)], [0, 1, 0], [-np.sin(angle), 0, np.cos(angle)]])
    data["cameras"][3]["rotation"] = (yaw @ turned).tolist()
    (scan / "cameras.json").write_text(json.dumps(data))
    audit = audit_scan(scan)
    assert [c.name for c in audit.misaligned] == ["frame_00003.jpg"]
    assert abs(audit.cameras[3].shift[0]) > 5
    assert checks(audit)["photo/pose names"] and checks(audit)["photo orientation"]


def test_scans_are_found_in_a_scans_folder_and_in_the_demo_layout(good, tmp_path):
    shutil.copytree(good, tmp_path / "scans" / "abc")
    (tmp_path / "scans" / ".abc.123.tmp").mkdir()
    assert find_scans(tmp_path / "scans") == [(tmp_path / "scans" / "abc", "scan")]
    demo = tmp_path / "demo" / "room" / "before"
    demo.mkdir(parents=True)
    (demo / "model.json").write_text("{}")
    (demo / "cameras.json").write_text("{}")
    assert find_scans(tmp_path / "demo") == [(demo, "demo")]


def test_ply_reader_reads_what_the_pipeline_writes(tmp_path):
    xyz = np.arange(12, dtype=np.float64).reshape(4, 3)
    _write_ply(tmp_path / "p.ply", xyz, np.full((4, 3), 7, np.uint8), np.zeros((4, 3)), np.full(4, 0.01), np.array([0, 1, 2, 0]))
    ply = read_ply(tmp_path / "p.ply")
    assert np.allclose(np.stack([ply["x"], ply["y"], ply["z"]], 1), xyz) and list(ply["tier"]) == [0, 1, 2, 0]
