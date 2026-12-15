import unittest
from unittest.mock import patch

import numpy as np

from benchmarks.alignment import matrix, project
from benchmarks.camera_visibility import inspect_room, scan_to_world
from twin.geometry import Camera, sample_depth_buffers, visibility_evidence, yaw_rotation


class CameraVisibilityTests(unittest.TestCase):
    def test_empty_depth_blocked_surface_and_empty_space_are_distinct(self):
        camera = Camera(np.zeros(3), np.eye(3), np.ones(2), np.zeros(2), (4, 1))
        depth = np.array([[np.inf, 1., 2., 4.]])
        # At depth 2 these project to four consecutive pixels. The last point is behind the lens.
        points = np.array([[0, 0, 2], [2, 0, 2], [4, 0, 2], [6, 0, 2], [0, 0, -2]])
        one_view = [(camera, depth)]

        def evidence(views):
            return visibility_evidence(len(points), sample_depth_buffers(points, views), 0.08, diagnostics=True)

        result = evidence(one_view)
        self.assertEqual(result["in_view"], 0.8)
        self.assertEqual(result["no_depth"], 0.2)
        self.assertEqual(result["occluded"], 0.2)
        self.assertEqual(result["occupied"], 0.2)
        self.assertEqual(result["reached"], 0.4)
        self.assertEqual(result["free"], 0)
        self.assertEqual(evidence(one_view * 2)["free"], 0.2)

    def test_recorded_move_keeps_evidence_from_both_opposite_scans(self):
        world = np.eye(4).tolist()
        source = {"before": 0, "after": 0}
        cluster = [[0.0, 0.0, 2.0]]
        run = {"predictions": [{"kind": "moved"}], "after_to_world": world,
               "evidence": {"before": [cluster], "after": [cluster], "sources": [source]}}
        room = {"runs": {"100": run, "shipped": {"after_to_world": world}}}
        scans = {"before": ("before", [[0, 0, 4]]), "after": ("after", [[0, 0, 1]])}
        camera = Camera(np.zeros(3), np.eye(3), np.array([10, 10]), np.array([8, 8]), (16, 16))
        with patch("benchmarks.camera_visibility.scan_inputs", return_value=(scans, np.eye(4))), \
             patch("benchmarks.camera_visibility.room_cameras", return_value=[camera, camera]):
            inspect_room("room", room, "100", None)
            self.assertNotIn("camera_visibility", source)
            inspect_room("room", room, "100", None, record=True)
        sparse = source["camera_visibility"]["sparse"]
        self.assertEqual(sparse["before"]["free"], 1.0)
        self.assertEqual(sparse["after"]["occluded"], 1.0)

    def test_measured_after_and_fixed_before_preserve_camera_rays(self):
        before = matrix(0.5, yaw_rotation(0.9), [-1, 2, 3])
        saved = matrix(1.7, yaw_rotation(-0.5), [4, 0, 2])
        measured = matrix(1.2, yaw_rotation(0.1), [3, 0, 2])
        room = {"runs": {"shipped": {"after_to_world": (before @ saved).tolist()}}}
        transforms = scan_to_world(room, {"after_to_world": (before @ measured).tolist()}, saved)
        np.testing.assert_allclose(transforms["before"], before, atol=1e-10)
        np.testing.assert_allclose(transforms["after"], before @ measured)
        camera = Camera(np.zeros(3), np.eye(3), np.array([60, 80]), np.array([32, 12]), (100, 50))
        points = np.array([[0.1, -0.1, 2], [-0.2, 0.2, 3]])
        for transform in transforms.values():
            linear = transform[:3, :3]
            scale = np.linalg.norm(linear[:, 0])
            placed = camera.transformed(scale, linear / scale, transform[:3, 3])
            pixels, depth = placed.project(project(points, transform))
            np.testing.assert_allclose(pixels, camera.project(points)[0])
            np.testing.assert_allclose(depth, scale * points[:, 2])
