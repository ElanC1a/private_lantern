"""Where mapping starts its lens: which frames the quick estimate uses, and which results it trusts.
COLMAP's mapping is replaced by a stub, so this runs in a second."""

import pycolmap
import pytest

from reconstruction import sfm

WIDTH, HEIGHT = 960, 540
GUESS = 0.8 * WIDTH


def camera(focal: float) -> pycolmap.Camera:
    return pycolmap.Camera(camera_id=1, model="SIMPLE_RADIAL", width=WIDTH, height=HEIGHT, params=[focal, WIDTH / 2, HEIGHT / 2, 0.0])


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "database.db"
    db = pycolmap.Database.open(path)
    db.write_camera(camera(GUESS))
    db.close()
    return path


def focal_in(database) -> float:
    db = pycolmap.Database.open(database)
    try:
        return next(iter(db.read_all_cameras())).mean_focal_length()
    finally:
        db.close()


def stub_mapping(monkeypatch, focal: float) -> list:
    """Make the estimate pass land on `focal`; returns the frames it was asked to map."""
    calls = []

    def fake_map(database, image_dir, out_dir, num_frames, options, progress, calibration_pass, image_names, estimate_only):
        calls.append(image_names)
        model = pycolmap.Reconstruction()
        model.add_camera(camera(focal))
        return model

    monkeypatch.setattr(sfm, "_map", fake_map)
    return calls


def test_the_estimate_uses_the_sharpest_frame_of_each_stretch(database, tmp_path, monkeypatch):
    calls = stub_mapping(monkeypatch, 700.0)
    names = [f"frame_{i:05d}.jpg" for i in range(120)]
    sharpness = {name: (10.0 if i % 2 else 1.0) for i, name in enumerate(names)}  # every other frame blurred
    sfm._estimate_lens(database, tmp_path, names, tmp_path / "lens", sfm.SfmOptions(), None, sharpness)
    assert calls[0] == names[1::2]  # 60 frames, all sharp
    assert focal_in(database) == pytest.approx(700.0)


def test_without_sharpness_every_kth_frame(database, tmp_path, monkeypatch):
    calls = stub_mapping(monkeypatch, 700.0)
    names = [f"frame_{i:05d}.jpg" for i in range(120)]
    sfm._estimate_lens(database, tmp_path, names, tmp_path / "lens", sfm.SfmOptions(), None)
    assert calls[0] == names[::2]


@pytest.mark.parametrize("wild", [156.5, 1700.4])  # what the blurred demo room gave without the sharp subset
def test_an_implausible_estimate_is_not_used(database, tmp_path, monkeypatch, wild):
    stub_mapping(monkeypatch, wild)
    names = [f"frame_{i:05d}.jpg" for i in range(120)]
    sfm._estimate_lens(database, tmp_path, names, tmp_path / "lens", sfm.SfmOptions(), None)
    assert focal_in(database) == pytest.approx(GUESS)


def test_an_implausible_live_lens_is_not_reused(database):
    assert sfm._set_lens(database, camera(720.0), sfm.SfmOptions())
    assert focal_in(database) == pytest.approx(720.0)
    assert not sfm._set_lens(database, camera(400.0), sfm.SfmOptions())
    assert focal_in(database) == pytest.approx(720.0)
