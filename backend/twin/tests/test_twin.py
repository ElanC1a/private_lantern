"""The twin end to end on synthetic scans with known objects (tests/synthetic.py).

Each scenario writes a before and an after scan directory, builds both scenes with perfect
masks (OraclePerception) and compares them through the real registration, matching and
visibility reasoning.
"""

import numpy as np

from twin.compare import compare_scans
from twin.geometry import Camera, depth_buffer, visible
from twin.pipeline import build_scene, decode_mask, encode_mask, load_scene
from twin.schema import ChangeStatus, Scene
from twin.tests.synthetic import OraclePerception, Room, Thing, Transform, write_scan

CHAIR = (0.5, 0.9, 0.5)
TABLE = (1.4, 0.75, 0.8)
CABINET = (0.6, 1.9, 0.5)


def furnished(**changes):
    things = {
        "chair1": Thing("chair1", "chair", (2.0, 1.2), CHAIR),
        "chair2": Thing("chair2", "chair", (-2.0, 1.2), CHAIR),
        "table": Thing("table", "table", (0.3, -1.7), TABLE),
        "cabinet": Thing("cabinet", "object", (-2.4, -1.9), CABINET),
    }
    for name, thing in changes.items():
        if thing is None:
            things.pop(name)
        else:
            things[name] = thing
    return Room(things=list(things.values()))


def run(tmp_path, before_room, after_room, after_transform=Transform(), metric=False):
    a = write_scan(tmp_path / "before", before_room, seed=1, metric=metric)
    b = write_scan(tmp_path / "after", after_room, seed=2, transform=after_transform, metric=metric)
    perception = OraclePerception(a, b)
    return compare_scans(tmp_path / "before", tmp_path / "after", "test", perception)


def by_status(comparison, label=None):
    found = {}
    for change in comparison.changes:
        if label is None or change.label == label:
            found.setdefault(change.status, []).append(change)
    return found


def test_projection_round_trip_and_occlusion():
    camera = Camera(np.zeros(3), np.eye(3), np.array([100.0, 100.0]), np.array([80.0, 60.0]), (160, 120))
    points = np.array([[0.2, -0.1, 2.0], [0.0, 0.0, 4.0]])
    pixels, depth = camera.project(points)
    back = ((pixels - camera.principal_point) / camera.focal * depth[:, None])
    np.testing.assert_allclose(np.column_stack((back, depth)), points)
    # A wall at 3 m hides the point at 4 m behind it, not the one at 2 m in front.
    wall = np.column_stack((np.random.default_rng(0).uniform(-3, 3, (20000, 2)), np.full(20000, 3.0)))
    small, buffer = depth_buffer(camera, wall)
    seen, _ = visible(camera, small, buffer, points, 0.05)
    assert seen.tolist() == [True, False]


def test_scene_labels_objects_from_masks_and_keeps_unlabelled_geometry(tmp_path):
    masks = write_scan(tmp_path / "scan", furnished(), seed=1)
    scene = build_scene(tmp_path / "scan", OraclePerception(masks))
    labels = sorted(o.label for o in scene.objects)
    assert labels.count("chair") == 2 and "table" in labels
    assert "object" in labels  # the cabinet: no detector class, still an object
    assert scene.units.kind == "estimated-metres" and abs(scene.units.to_metres - 1) < 0.05
    chair = next(o for o in scene.objects if o.label == "chair")
    assert chair.observations and chair.views >= 2
    # Serialisation round trip of the versioned schema.
    assert Scene.model_validate_json(scene.model_dump_json(by_alias=True)) == scene
    assert load_scene(tmp_path / "scan").schema_ == "lantern.twin.scene/1"


def test_unchanged_room_in_another_frame_reports_no_change(tmp_path):
    room = furnished()
    comparison = run(tmp_path, room, room, Transform(yaw=1.1, scale=2.5, shift=(4.0, -1.0, 7.0)))
    assert comparison.registration.status == "ok"
    assert abs(comparison.registration.scale - 0.4) < 0.01
    assert set(by_status(comparison)) == {ChangeStatus.UNCHANGED}


def test_one_of_two_identical_chairs_moved(tmp_path):
    after = furnished(chair1=Thing("chair1", "chair", (1.0, 2.0), CHAIR))
    comparison = run(tmp_path, furnished(), after, Transform(yaw=0.4, shift=(1.0, 0.0, -2.0)))
    chairs = by_status(comparison, "chair")
    (moved,) = chairs[ChangeStatus.MOVED]
    assert abs(moved.distance_m - np.hypot(1.0, 0.8)) < 0.15
    assert len(chairs[ChangeStatus.UNCHANGED]) == 1  # the other chair is not swapped in


def test_removed_and_added_chairs(tmp_path):
    comparison = run(tmp_path, furnished(chair2=None), furnished(chair1=None))
    chairs = by_status(comparison, "chair")
    assert len(chairs.get(ChangeStatus.REMOVED, [])) == 1 and len(chairs.get(ChangeStatus.ADDED, [])) == 1
    removed, added = chairs[ChangeStatus.REMOVED][0], chairs[ChangeStatus.ADDED][0]
    assert removed.before_centre[0] > 1 and added.after_centre[0] < -1
    assert removed.evidence["free"] > 0.5


def test_table_rotated_in_place(tmp_path):
    after = furnished(table=Thing("table", "table", (0.3, -1.7), TABLE, yaw=np.radians(40)))
    comparison = run(tmp_path, furnished(), after, metric=True)
    (rotated,) = by_status(comparison, "table")[ChangeStatus.ROTATED]
    assert abs(abs(rotated.rotation_degrees) - 40) < 6
    assert rotated.distance_m < 0.15


def test_object_hidden_in_the_second_scan_is_not_called_removed(tmp_path):
    # A tall screen between the cameras and the chair: the after scan cannot see where the chair is.
    screen = Thing("screen", "object", (1.35, 0.85), (0.05, 2.4, 1.6), yaw=np.radians(-35))
    after = furnished(chair1=None, screen=screen)
    comparison = run(tmp_path, furnished(), after)
    chair_changes = [c for c in comparison.changes if c.label == "chair" and c.before is not None and c.before_centre and c.before_centre[0] > 1]
    assert chair_changes and chair_changes[0].status in (ChangeStatus.POSSIBLY_OCCLUDED, ChangeStatus.NOT_OBSERVED, ChangeStatus.UNCERTAIN)


def test_failed_registration_claims_no_movement(tmp_path):
    other = Room(width=2.0, depth=9.0, things=[Thing("pillar", "object", (0.0, 3.0), (0.3, 2.0, 0.3))])
    comparison = run(tmp_path, furnished(), other)
    if comparison.registration.status == "failed":
        assert all(c.status == ChangeStatus.UNCERTAIN for c in comparison.changes)
    else:
        assert comparison.registration.confidence < 0.5


def test_mask_encoding_round_trip():
    mask = np.random.default_rng(0).random((17, 23)) > 0.6
    np.testing.assert_array_equal(decode_mask(encode_mask(mask), mask.shape), mask)
