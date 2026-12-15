import unittest

import numpy as np

from benchmarks.verification import camera_verdict, floor_verdict
from benchmarks.verify_changes import measures, reverse_replay
from twin.geometry import Camera


class CameraVerificationTests(unittest.TestCase):
    points = np.array([(x, y, 2) for x in (-0.06, 0, 0.06) for y in (-0.06, 0, 0.06)])

    def view(self, x, depth):
        camera = Camera(np.array([x, 0, 0]), np.eye(3), np.array([20, 20]), np.array([16, 16]), (32, 32))
        return camera, np.full((32, 32), depth)

    def verify(self, *views):
        return camera_verdict(self.points, views, 0.1)

    def test_adjacent_frames_and_missing_depth_do_not_confirm(self):
        for other in (self.view(0, 4), self.view(0.01, 4), self.view(0.5, np.inf)):
            self.assertEqual(self.verify(self.view(0, 4), other)["status"], "uncertain")

    def test_hidden_object_stays_uncertain_until_clear_views_separate_the_cases(self):
        blockers = (self.view(-0.7, 1), self.view(0.7, 1))
        self.assertEqual(self.verify(*blockers)["status"], "uncertain")
        self.assertEqual(self.verify(*blockers, self.view(-0.5, 2), self.view(0.5, 2))["status"], "uncertain")
        self.assertEqual(self.verify(*blockers, self.view(-0.5, 4), self.view(0.5, 4))["status"], "confirmed")

    def test_discontinuity_and_conflicting_depth_are_not_positive_evidence(self):
        first = self.view(-0.5, 4)
        second = self.view(0.5, 4)
        second[1][::2] = 6
        self.assertEqual(self.verify(first, second)["status"], "uncertain")
        verdict = self.verify(first, self.view(0.5, 4), self.view(-0.6, 2), self.view(0.6, 2))
        self.assertEqual(verdict["status"], "uncertain")
        self.assertEqual(verdict["conflicting_points"], len(self.points))


class FloorVerificationTests(unittest.TestCase):
    def test_separate_treads_and_protruding_points(self):
        grid = np.linspace(-0.6, 0.6, 31)
        floor = np.array([(x, 0 if x < 0 else 0.15, z) for x in grid for z in grid])
        before, after = floor[::2], floor[1::2]
        treads = np.array([[-0.35, 0, 0], [0.35, 0.15, 0]])
        self.assertEqual(floor_verdict(treads, (before, after), 0.1)["status"], "same local surface")
        edge = np.array([[-0.001, 0, 0]])
        self.assertEqual(floor_verdict(edge, (before, after), 0.1)["status"], "unresolved")
        unchanged = np.array([[-0.35, 0, 0]])
        box_top = np.array([[-0.35, 0.12, 0]])
        cluster = np.concatenate((unchanged, box_top))
        verdict = floor_verdict(cluster, (before, np.concatenate((after, box_top))), 0.1)
        self.assertEqual(verdict["supported_points"], 1)
        self.assertEqual(verdict["status"], "unresolved")


class ReplayTests(unittest.TestCase):
    def test_reverse_keeps_marker_source_and_scores_as_missing(self):
        run = {"predictions": [{"kind": "new", "position": [1, 2, 3]}],
               "evidence": {"before": [], "after": [[[1, 2, 3]]],
                            "sources": [{"before": None, "after": 0}]}}
        reversed_run = reverse_replay(run)
        self.assertEqual(reversed_run["evidence"]["before"], run["evidence"]["after"])
        self.assertEqual(reversed_run["evidence"]["sources"], [{"before": 0, "after": None}])
        truth = {"label": "crate", "kind": "missing", "position": [1, 2, 3], "size": [1, 1, 1]}
        summary = measures([truth], reversed_run["predictions"], ["confirmed"], 0.2)
        self.assertEqual(summary["by_kind"]["missing"]["hits"], 1)
        self.assertEqual(run["predictions"][0]["kind"], "new")
