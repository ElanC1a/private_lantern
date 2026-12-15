import unittest

import numpy as np

from benchmarks.alignment import TRUTH, evaluate, matrix, score
from demo_geometry import (
    DEMO_FOCAL, DEMO_FRAME_COUNT, DEMO_HEIGHT, DEMO_WIDTH, DEMO_WALKS, demo_walk_poses, seminar_furniture_poses,
    seminar_perimeter_poses,
)


class ScoringTests(unittest.TestCase):
    def test_move_requires_the_right_kind_and_both_ends_and_counts_once(self):
        start, end = [1, 0.5, 2], [3, 0.5, 1]
        move = {"kind": "moved", "position": end, "previous_position": start}
        truth = [dict(move, label="chair", size=[0.5, 1, 0.5])]
        predictions = [
            dict(move, previous_position=[9, 2, 9]), {"kind": "new", "position": end},
            move.copy(), move.copy(),
        ]
        self.assertEqual(score(truth, predictions, 0.2), {"hits": 1, "false_alarms": 3, "missed": []})
        self.assertIsNone(predictions[0]["matched_object"])
        self.assertIsNone(predictions[1]["matched_object"])

    def test_alignment_error_is_measured_in_room_coordinates(self):
        rotation = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
        before = matrix(0.5, rotation, [4, 1, 2])
        transform = matrix(1.2, np.eye(3), [2, 0, -5])
        after = before @ transform
        transform[0, 3] += 0.2
        result = evaluate(transform, [], before, after, [], 0.2)
        self.assertAlmostEqual(result["translation_cm"], 10)
        self.assertAlmostEqual(result["scale_error_pct"], 0)
        self.assertAlmostEqual(result["rotation_deg"], 0)


class CaptureTests(unittest.TestCase):
    def test_furniture_walk_puts_both_endpoints_of_each_move_in_frame(self):
        centers, rotations = seminar_furniture_poses(DEMO_FRAME_COUNT)
        # Test the region around the seat rather than just the top of a chair back.
        offsets = np.array([[-0.2, 0, -0.2], [0.2, 0, -0.2], [0.2, 0, 0.2], [-0.2, 0, 0.2]])
        for event in TRUTH["seminar-room"]["events"]:
            for endpoint in ("position", "previous_position"):
                if endpoint not in event:
                    continue
                samples = np.asarray(event[endpoint]) + offsets
                camera_points = (samples[None, :, :] - centers[:, None, :]) @ rotations
                x, y, z = camera_points.transpose(2, 0, 1)
                in_frame = (z > 0) & (abs(x) * DEMO_FOCAL < z * DEMO_WIDTH / 2) & (abs(y) * DEMO_FOCAL < z * DEMO_HEIGHT / 2)
                with self.subTest(object=event["label"], endpoint=endpoint):
                    self.assertGreaterEqual(np.count_nonzero(in_frame.all(axis=1)), 10)

    def test_perimeter_walk_keeps_the_furniture_lap_and_films_each_edge_up_close(self):
        centers, rotations = seminar_perimeter_poses(DEMO_FRAME_COUNT)
        inward, facing = seminar_furniture_poses(DEMO_FRAME_COUNT)
        np.testing.assert_array_equal(centers[:DEMO_FRAME_COUNT], inward)
        np.testing.assert_array_equal(rotations[:DEMO_FRAME_COUNT], facing)

        # Four floor corners and four wall midpoints, 15 cm inside the room boundary.
        edges = np.array([(x, 0, z) for x in (-3.35, 0, 3.35) for z in (-2.65, 0, 2.65) if x or z])
        offsets = edges - centers[-DEMO_FRAME_COUNT:, None, :]
        x, y, z = (offsets @ rotations[-DEMO_FRAME_COUNT:]).transpose(2, 0, 1)
        close = np.linalg.norm(offsets, axis=2) < 4
        in_frame = (z > 0) & (abs(x) * DEMO_FOCAL < z * DEMO_WIDTH / 2) & (abs(y) * DEMO_FOCAL < z * DEMO_HEIGHT / 2)
        self.assertTrue(np.all((close & in_frame).sum(axis=0) >= 10))
        # No abrupt cut between the inward and outward recordings.
        successive = (rotations[1:, :, 2] * rotations[:-1, :, 2]).sum(axis=1)
        self.assertTrue(np.all(successive > np.cos(np.deg2rad(8))))

    def test_shipped_walks_film_the_middle_and_every_change_without_a_cut(self):
        from reconstruction.demo_rooms import ROOMS, check_clearance

        for room in DEMO_WALKS:
            centers, rotations = demo_walk_poses(room)
            check_clearance(ROOMS[room], centers)

            def frames_seeing(point):
                x, y, z = ((np.asarray(point) - centers) @ rotations).T
                return np.count_nonzero((z > 0) & (abs(x) * DEMO_FOCAL < z * DEMO_WIDTH / 2) & (abs(y) * DEMO_FOCAL < z * DEMO_HEIGHT / 2))

            ends = [e[k] for e in TRUTH[room]["events"] for k in ("position", "previous_position") if k in e]
            with self.subTest(room=room):
                self.assertGreaterEqual(frames_seeing([0.0, 0.0, 0.0]), 20)  # the floor in the middle
                self.assertTrue(all(frames_seeing(end) >= 10 for end in ends))
                successive = (rotations[1:, :, 2] * rotations[:-1, :, 2]).sum(axis=1)
                self.assertTrue(np.all(successive > np.cos(np.deg2rad(8))))
