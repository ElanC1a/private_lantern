"""LiveMapper on the synthetic room. Takes about a minute (COLMAP)."""

import cv2
import numpy as np
import pycolmap

from live.feedback import direction_coverage
from live.mapper import _partners, _subset, LiveMapper, MapperOptions
from reconstruction import Scan, process_scan


def test_frame_by_frame_mapping(room_frames, tmp_path):
    scan = Scan(tmp_path)
    mapper = LiveMapper(scan, MapperOptions(map_every=20, min_frames_to_map=20, background_mapping=False))
    for i, jpeg in enumerate(room_frames):
        name = scan.add_frame(jpeg).name
        names = scan.frame_names()
        mapper.update(names)
        assert mapper.is_tracked(name, names[:-1])
        if i < 19:
            assert mapper.sparse is None

    assert mapper.sparse is not None
    assert mapper.sparse.registered >= 0.9 * 40  # mapped at 20 and 40 frames
    assert sum(direction_coverage(mapper.sparse.yaws)) >= 10  # one full turn

    db = pycolmap.Database.open(scan.live_database)
    assert db.num_cameras() == 1 and db.num_images() == 40
    camera = next(iter(db.read_all_cameras()))
    keypoints = db.read_keypoints(db.read_image_with_name(names[0]).image_id)
    db.close()
    # Features come from 640 px images, but keypoints and lens are in the stored frame's pixels,
    # so the rough model's lens can seed processing's.
    assert (camera.width, camera.height) == cv2.imdecode(np.frombuffer(room_frames[0], np.uint8), cv2.IMREAD_COLOR).shape[1::-1]
    assert keypoints[:, 0].max() > 0.6 * camera.width


def test_unrelated_frame_is_not_tracked(room_frames, tmp_path):
    scan = Scan(tmp_path)
    mapper = LiveMapper(scan)
    for jpeg in room_frames[:3]:
        scan.add_frame(jpeg)
    noise = np.random.default_rng(0).integers(0, 255, (480, 640, 3), dtype=np.uint8)
    scan.add_frame(cv2.imencode(".jpg", noise)[1].tobytes())
    names = scan.frame_names()
    mapper.update(names)
    assert mapper.is_tracked(names[2], names[:2])
    assert not mapper.is_tracked(names[3], names[:3])


def test_live_features_stay_out_of_processing(room_frames, tmp_path):
    scan = Scan(tmp_path)
    mapper = LiveMapper(scan, MapperOptions(map_every=20, min_frames_to_map=20, background_mapping=False))
    for jpeg in room_frames:
        scan.add_frame(jpeg)
        mapper.update(scan.frame_names())
    assert scan.live_database.is_file() and not scan.database.exists()
    result = process_scan(scan.root)  # full-size features of its own, starting from the live lens
    assert result.status == "ok", result.error
    assert result.num_registered >= 36
    db = pycolmap.Database.open(scan.database)
    assert db.num_images() == len(room_frames)
    db.close()


def test_frames_between_rebuilds_are_placed_where_the_next_rebuild_puts_them(room_frames, tmp_path):
    from reconstruction.tests.test_reconstruction import umeyama

    scan = Scan(tmp_path)
    mapper = LiveMapper(scan, MapperOptions(map_every=20, min_frames_to_map=20))
    for jpeg in room_frames[:20]:
        scan.add_frame(jpeg)
    mapper.update(scan.frame_names())
    assert mapper.mapping  # the rebuild runs in the background...
    mapper.wait()
    first = mapper.sparse
    assert first.version == 1

    placed = {}
    for jpeg in room_frames[20:30]:  # ...and frames keep being placed against it
        name = scan.add_frame(jpeg).name
        names = scan.frame_names()
        mapper.update(names)
        localization = mapper.localize(name, names[:-1])
        assert localization is not None and localization.version == 1, name
        rotation, translation = np.array(localization.view.cam_from_world)[:, :3], np.array(localization.view.cam_from_world)[:, 3]
        placed[name] = -rotation.T @ translation

    mapper.update(scan.frame_names(), force_map=True)
    second = pycolmap.Reconstruction(scan.live_dir / "sparse" / next(p.name for p in (scan.live_dir / "sparse").iterdir()))
    assert mapper.sparse.version == 2

    def centres(structure_cameras, count):
        return np.array(structure_cameras[:count])

    # Each rebuild has its own frame: align the first model's cameras onto the second's.
    s, r, t = umeyama(centres(first.structure.cameras, 20), centres(mapper.sparse.structure.cameras, 20))
    path = np.array(mapper.sparse.structure.cameras)
    scale = np.linalg.norm(path - path.mean(axis=0), axis=1).mean()
    errors = [np.linalg.norm(s * r @ placed[n] + t - path[20 + k]) / scale for k, n in enumerate(sorted(placed))]
    # Without bundle adjustment, placing frame after frame drifts (about 1.5% of the room per
    # frame on this fast synthetic turn, 9 degrees per frame). Each rebuild resets it.
    assert max(errors[:5]) < 0.1, errors
    assert max(errors) < 0.25, errors


def test_a_late_rebuild_catches_up_with_the_frames_analysed_meanwhile(room_frames, tmp_path):
    scan = Scan(tmp_path)
    mapper = LiveMapper(scan, MapperOptions(map_every=1000, min_frames_to_map=20, background_mapping=False, localization_window=3))
    for jpeg in room_frames[:20]:
        scan.add_frame(jpeg)
    mapper.update(scan.frame_names(), force_map=True)  # the model of frames 0-19 arrives...
    for jpeg in room_frames[20:28]:  # ...only after 8 more frames were analysed (not placed in it)
        scan.add_frame(jpeg)
        mapper.update(scan.frame_names())
    names = scan.frame_names()
    # The newest frames in the model are 8 behind the camera (9 degrees of turn per frame here), out
    # of reach of the next frame, until the frames in between are placed, oldest first.
    mapper.catch_up(names)
    assert all(name in mapper._model.links for name in names[20:28])
    scan.add_frame(room_frames[28])
    names = scan.frame_names()
    mapper.update(names)
    assert mapper.localize(names[28], names[:28]) is not None
    mapper.catch_up(names[:28])  # once per model: nothing left to do
    assert mapper._model.caught_up


def test_each_frame_is_matched_with_a_fixed_number_of_partners():
    assert _partners(0, 5) == []
    assert _partners(3, 5) == [0, 1, 2]
    assert _partners(40, 5) == [35, 36, 37, 38, 39, 32, 24, 8]
    assert len(_partners(10_000, 5)) == 5 + 11  # grows with the logarithm of the scan, not with it


def test_a_rebuild_maps_a_bounded_connected_subset():
    names = [f"frame_{i:05d}.jpg" for i in range(1000)]
    assert _subset(names[:50], 60, 10) == names[:50]
    for n in (61, 100, 333, 1000):
        subset = _subset(names[:n], 60, 10)
        assert len(subset) <= 60 and subset[-10:] == names[n - 10 : n]
        index = [names.index(name) for name in subset]
        for a, b in zip(index, index[1:]):
            assert a in _partners(b, 5)  # each frame of the subset was matched with the one before
