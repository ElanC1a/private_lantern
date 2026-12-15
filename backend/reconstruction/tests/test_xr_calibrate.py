"""Phone depth calibrated against the triangulated points (reconstruction/xr/calibrate.py).

Run from `backend/`:  python -m pytest reconstruction/tests/test_xr_calibrate.py -v   (a few seconds)
"""

import importlib

import numpy as np
import pycolmap
import pytest

from reconstruction.demo_rooms import _nearest
from reconstruction.xr.calibrate import CalibrationOptions, _sample, calibrate, heldout, observations
from reconstruction.xr.capture import XrFrame
from reconstruction.xr.depth import DepthFrame
from reconstruction.xr.simulate import DepthError, sensor_depth

from .synthetic_room import FURNITURE, ROOM, camera_path

calibrate_module = importlib.import_module("reconstruction.xr.calibrate")  # (the package exports the function as `calibrate`)

W, H, FOCAL = 160, 120, 120.0
BOXES = [ROOM, *FURNITURE]
NUM = 36


def _rays(w, h, f):
    u, v = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    return np.stack([(u - w / 2) / f, (v - h / 2) / f, np.ones_like(u)], axis=-1).reshape(-1, 3)


def _scene(error: DepthError, points_per_frame: int = 600):
    """Depth frames of a walk around the synthetic room (exact poses, phone depth with `error`),
    their true depth, and a model whose points lie exactly on the room's surfaces, each seen by
    three consecutive frames."""
    centres, rotations = camera_path(NUM)
    rng = np.random.default_rng(0)
    frames, truths, observed = [], [], [[] for _ in range(NUM)]
    points = []
    for i in range(NUM):
        dirs = _rays(W, H, FOCAL) @ rotations[i].T
        true = _nearest(np.broadcast_to(centres[i], dirs.shape), dirs, BOXES).reshape(H, W).astype(np.float32)
        truths.append(true)
        depth = sensor_depth(true, error, seed=i)
        pose = np.c_[rotations[i], centres[i]]
        frame = XrFrame(name=f"frame_{i:05d}.jpg", world_from_camera=pose, focal=(FOCAL, FOCAL), principal_point=(W / 2, H / 2),
                        width=W, height=H, time=float(i))
        frames.append(DepthFrame(frame, pose, depth))
        for p in rng.integers(0, W * H, points_per_frame):
            points.append(centres[i] + dirs[p] * true.ravel()[p])
    tracks = []
    for j, xyz in enumerate(points):
        first = j // points_per_frame
        track = []
        for i in range(first, min(first + 3, NUM)):
            local = (xyz - centres[i]) @ rotations[i]
            u, v = FOCAL * local[0] / local[2] + W / 2, FOCAL * local[1] / local[2] + H / 2
            if local[2] > 0.1 and 0 <= u < W and 0 <= v < H and abs(truths[i][int(v), int(u)] - local[2]) < 0.02:  # visible
                track.append((i, len(observed[i])))
                observed[i].append((u, v))
        tracks.append(track)

    model = pycolmap.Reconstruction()
    model.add_camera_with_trivial_rig(pycolmap.Camera(model="PINHOLE", width=W, height=H, params=[FOCAL, FOCAL, W / 2, H / 2], camera_id=1))
    for i in range(NUM):
        keypoints = np.array(observed[i], dtype=np.float64).reshape(-1, 2)
        image = pycolmap.Image(name=frames[i].frame.name, keypoints=keypoints, camera_id=1, image_id=i + 1)
        model.add_image_with_trivial_frame(image, pycolmap.Rigid3d(pycolmap.Rotation3d(rotations[i].T), -rotations[i].T @ centres[i]))
    for xyz, track in zip(points, tracks):
        if len(track) >= 3:
            elements = pycolmap.Track()
            for i, k in track:
                elements.add_element(i + 1, k)
            model.add_point3D(xyz, elements)
    return frames, truths, model


def _relative_error(frames, truths, lo, hi):
    """Median of measured / true - 1 over the pixels whose true depth is in [lo, hi)."""
    out = []
    for frame, true in zip(frames, truths):
        known = (frame.depth > 0) & (true >= lo) & (true < hi)
        out.append(frame.depth[known] / true[known] - 1)
    return float(np.median(np.concatenate(out)))


def test_a_depth_bias_that_grows_with_distance_is_measured_and_taken_out():
    frames, truths, model = _scene(DepthError(width=W, holes=0, outliers=0, far_bias=-0.05))
    calibrated, calibration = calibrate(model, frames)
    assert calibrated is not frames and calibration.observations > 5000
    assert len(calibration.depth) >= 5  # 1-3 m: the room's walls seen from its middle
    for depth, ratio in zip(calibration.depth, calibration.ratio):
        # measured = true (1 - 0.05 (true - 1.5)): the factor back, less the tolerance
        expected = 1 / (1 - 0.05 * max(depth - 1.5, 0)) - 1
        expected = np.sign(expected) * max(abs(expected) - CalibrationOptions().tolerance, 0)
        assert ratio - 1 == pytest.approx(expected, abs=0.01)
    before = _relative_error(frames, truths, 2.0, 3.0)
    after = _relative_error(calibrated, truths, 2.0, 3.0)
    assert before < -0.03
    assert abs(after) < 0.015 and abs(after) < abs(before) / 2


def test_the_calibration_is_applied_when_it_predicts_held_out_points_better():
    frames, _, model = _scene(DepthError(width=W, holes=0, outliers=0, far_bias=-0.03))
    calibrated, calibration = calibrate(model, frames)
    before, after = calibration.heldout
    assert calibration.applied and calibrated is not frames
    assert after < (1 - CalibrationOptions().min_improvement) * before
    report = calibration.report()
    assert report["applied"] is True and report["heldout_after"] < report["heldout_before"] and report["bands"]


def test_depth_without_a_bias_is_left_as_the_phone_measured_it():
    frames, _, model = _scene(DepthError(width=W, holes=0, outliers=0))
    calibrated, calibration = calibrate(model, frames)
    assert len(calibration.depth) >= 4 and np.all(calibration.ratio == 1)
    assert calibrated is frames and not calibration.applied
    before, after = calibration.heldout
    assert after == pytest.approx(before, rel=0.01)  # nothing to gain on held-out points either


def test_too_few_held_out_observations_leave_the_depth_as_measured():
    """A bias the fit finds, but not enough observations to check it on points it was not fitted on."""
    frames, _, model = _scene(DepthError(width=W, holes=0, outliers=0, far_bias=-0.03))
    rows = observations(model, frames)
    calibrated, calibration = calibrate(model, frames, CalibrationOptions(min_heldout=len(rows)))
    assert len(calibration.depth) and not np.all(calibration.ratio == 1)
    assert calibration.heldout is None and not calibration.applied and calibrated is frames
    assert calibration.report()["heldout_before"] is None


def test_the_held_out_check_is_deterministic_and_splits_by_point(monkeypatch):
    frames, _, model = _scene(DepthError(width=W, holes=0, outliers=0, far_bias=-0.03))
    rows = observations(model, frames)
    assert len(np.unique(rows[:, 3])) < len(rows)  # points seen in several frames
    assert heldout(rows) == heldout(rows.copy())
    assert heldout(rows) != heldout(rows, CalibrationOptions(seed=1))
    first, again = calibrate(model, frames)[1], calibrate(model, frames)[1]
    assert first.heldout == again.heldout and first.applied == again.applied

    fitted_on = []
    fit = calibrate_module.fit
    monkeypatch.setattr(calibrate_module, "fit", lambda train, options: fitted_on.append(set(train[:, 3])) or fit(train, options))
    heldout(rows)
    a, b = fitted_on  # each half's points, all of each point's observations with them
    assert not a & b and a | b == set(rows[:, 3])


def test_without_enough_observations_nothing_changes():
    frames, _, model = _scene(DepthError(width=W, holes=0, outliers=0, far_bias=-0.03), points_per_frame=3)
    calibrated, calibration = calibrate(model, frames)
    assert len(calibration.depth) == 0 and calibrated is frames and not calibration.applied


def test_observations_where_the_depth_map_has_an_edge_are_left_out():
    """The phone smooths depth across edges: a point there gets a mix of both sides' depth."""
    depth = np.full((H, W), 2.0, np.float32)
    depth[:, W // 2:] = 3.0  # a step half way across
    pose = np.c_[np.eye(3), np.zeros(3)]
    frame = XrFrame(name="f.jpg", world_from_camera=pose, focal=(FOCAL, FOCAL), principal_point=(W / 2, H / 2), width=W, height=H, time=0.0)
    xyz = np.array([[(10.5 - W / 2) / FOCAL * 2, 0, 2.0],             # flat, left
                    [(W / 2 - 0.5 - W / 2) / FOCAL * 2, 0, 2.0],      # on the step's left edge
                    [(W - 10.5 - W / 2) / FOCAL * 3, 0, 3.0]])        # flat, right
    rows = _sample(DepthFrame(frame, pose, depth), xyz, 0, CalibrationOptions().max_roughness)
    assert rows[:, 1].tolist() == [2.0, 3.0]
