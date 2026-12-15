import unittest

import numpy as np

from benchmarks.endpoint_verification import (EndpointOptions, Variant, attach_faded, camera_stages, evaluate_variant,
                                              predicted_endpoints, score_endpoints, variant_from_spec)
from benchmarks.verification import camera_verdict
from twin.geometry import Camera


POINTS = np.array([(x, y, 2) for x in (-0.06, 0, 0.06) for y in (-0.06, 0, 0.06)])


def view(x, depth, size=32, focal=20):
    camera = Camera(np.array([x, 0, 0]), np.eye(3), np.array([focal, focal]), np.array([size / 2, size / 2]),
                    (size, size))
    return camera, np.full((size, size), depth, dtype=float)


def clearing(x, subset, size=320, focal=200):
    """A view that sees past only the points in `subset` (5×5 depth patch around each)."""
    camera, buffer = view(x, np.inf, size, focal)
    pixels, _ = camera.project(POINTS[subset])
    for u, v in pixels.astype(int):
        buffer[v - 2:v + 3, u - 2:u + 3] = 4
    return camera, buffer


class CameraStagesTests(unittest.TestCase):
    def test_defaults_reproduce_the_benchmark_rule(self):
        blockers = (view(-0.7, 1), view(0.7, 1))
        striped = view(0.5, 4)
        striped[1][::2] = 6
        scenes = [(view(0, 4), view(0.01, 4)), blockers, (*blockers, view(-0.5, 4), view(0.5, 4)),
                  (view(-0.5, 4), striped), (view(-0.5, 4), view(0.5, 4), view(-0.6, 2), view(0.6, 2))]
        for views in scenes:
            expected = camera_verdict(POINTS, views, 0.1)
            actual = camera_stages(POINTS, views, 0.1)
            self.assertEqual(actual["status"], expected["status"])
            self.assertEqual(actual["largest_patch"], expected["largest_patch"])
            self.assertEqual(actual["supported_points"], expected["supported_points"])

    def test_stage_counts_shrink_monotonically(self):
        stages = camera_stages(POINTS, (view(-0.5, 4), view(0.5, 4)), 0.1)["stages"]
        order = ["points", "in_frame", "any_depth", "coherent_depth", "free_1_view", "free_2_views",
                 "free_separated", "not_same"]
        self.assertEqual([stages[k] for k in order], sorted((stages[k] for k in order), reverse=True))

    def test_patch_independence_accepts_a_patch_cleared_from_two_sides(self):
        left, right = [0, 1, 2, 3, 4, 5], [6, 7, 8]
        views = (clearing(-0.5, left), clearing(-0.48, left), clearing(0.5, right), clearing(0.48, right))
        self.assertEqual(camera_stages(POINTS, views, 0.1)["status"], "uncertain")
        patch = EndpointOptions(independence="patch")
        self.assertEqual(camera_stages(POINTS, views, 0.1, patch)["status"], "confirmed")

    def test_patch_independence_still_rejects_adjacent_frames_only(self):
        every = list(range(9))
        views = (clearing(-0.5, every), clearing(-0.48, every))
        self.assertEqual(camera_stages(POINTS, views, 0.1, EndpointOptions(independence="patch"))["status"],
                         "uncertain")

    def test_patch_independence_rejects_hidden_points(self):
        blockers = (view(-0.7, 1), view(0.7, 1), view(-0.5, 1), view(0.5, 1))
        verdict = camera_stages(POINTS, blockers, 0.1, EndpointOptions(independence="patch", min_depth_pixels=2))
        self.assertEqual(verdict["status"], "uncertain")


CHAIR = {"label": "chair", "kind": "moved", "previous_position": [0, 0.5, 0], "position": [3, 0.5, 0],
         "size": [0.5, 1, 0.5]}
STOOL = {"label": "stool", "kind": "moved", "previous_position": [0, 0.5, 3], "position": [3, 0.5, 3],
         "size": [0.5, 1, 0.5]}


class EndpointScoringTests(unittest.TestCase):
    def score(self, events, predictions, kept=None):
        sources = [{"before": i, "after": i} for i in range(len(predictions))]
        ends = predicted_endpoints(predictions, sources)
        return score_endpoints(events, ends, kept or [True] * len(ends), 0.2)

    def test_correct_link_counts_two_endpoints_and_one_link(self):
        detection, association = self.score([CHAIR], [dict(CHAIR)])
        self.assertEqual((detection["hits"], detection["false_alarms"], detection["misses"]), (2, 0, 0))
        self.assertEqual((association["correct"], association["wrong"]), (1, 0))

    def test_wrong_link_keeps_both_locations(self):
        crossed = [{"kind": "moved", "previous_position": CHAIR["previous_position"], "position": STOOL["position"]},
                   {"kind": "moved", "previous_position": STOOL["previous_position"], "position": CHAIR["position"]}]
        detection, association = self.score([CHAIR, STOOL], crossed)
        self.assertEqual(detection["hits"], 4)
        self.assertEqual((association["correct"], association["wrong"]), (0, 2))

    def test_standalone_ends_match_regardless_of_pairing(self):
        split = [{"kind": "missing", "position": CHAIR["previous_position"]},
                 {"kind": "new", "position": CHAIR["position"]}, {"kind": "new", "position": [9, 0, 9]}]
        detection, association = self.score([CHAIR], split)
        self.assertEqual((detection["hits"], detection["false_alarms"]), (2, 1))
        self.assertEqual(association["unresolved_both_ends"], 1)

    def test_withheld_end_breaks_the_link_and_is_counted(self):
        detection, association = self.score([CHAIR], [dict(CHAIR)], kept=[True, False])
        self.assertEqual((detection["hits"], detection["misses"], detection["withheld_true"]), (1, 1, 1))
        self.assertEqual((association["correct"], association["one_end_only"], association["links_shown"]), (0, 1, 0))

    def test_side_matters(self):
        detection, _ = self.score([CHAIR], [{"kind": "new", "position": CHAIR["previous_position"]}])
        self.assertEqual((detection["hits"], detection["false_alarms"]), (0, 1))


class ScopeTests(unittest.TestCase):
    def test_today_scope_exempts_linked_ends_and_endpoint_scope_checks_them(self):
        far = POINTS + [0, 0, 10]
        run = {"predictions": [dict(CHAIR)],
               "evidence": {"before": [far.tolist()], "after": [far.tolist()], "sources": [{"before": 0, "after": 0}]}}
        context = {"clouds": (far, far), "cell": 0.1, "buffers": lambda side, splat=0: [view(0, np.inf)]}
        today = evaluate_variant(run, [CHAIR], context, Variant("t", "camera", "standalone"), 0.2)
        ends = evaluate_variant(run, [CHAIR], context, Variant("e", "camera", "endpoints"), 0.2)
        self.assertEqual(today["association"]["correct"], 1)
        self.assertEqual(ends["association"]["correct"], 0)
        self.assertEqual(ends["detection"]["withheld"], 2)

    def test_variant_overrides(self):
        variant = variant_from_spec("today:min_angle_deg=4,independence=patch,floor_residual=true")
        self.assertEqual((variant.options.min_angle_deg, variant.options.independence, variant.options.floor_residual),
                         (4.0, "patch", True))
        self.assertEqual(variant.scope, "standalone")


class FadedMoveTests(unittest.TestCase):
    """A move from a faded place (changes/matching.py) has no `missing` cluster."""

    def test_old_end_without_saved_points_is_withheld_only_when_ends_are_checked(self):
        far = POINTS + [0, 0, 10]
        run = {"predictions": [dict(CHAIR)],
               "evidence": {"before": [], "after": [far.tolist()], "sources": [{"before": None, "after": 0}]}}
        context = {"clouds": (far, far), "cell": 0.1, "buffers": lambda side, splat=0: [view(-3, 20), view(3, 20)]}
        today = evaluate_variant(run, [CHAIR], context, Variant("t", "camera", "standalone"), 0.2)
        ends = evaluate_variant(run, [CHAIR], context, Variant("e", "camera", "endpoints"), 0.2)
        self.assertEqual((today["detection"]["hits"], today["association"]["correct"]), (2, 1))
        self.assertEqual([end["kept"] for end in ends["ends"]], [False, True])
        self.assertEqual((ends["detection"]["hits"], ends["detection"]["withheld_true"]), (1, 1))
        self.assertEqual((ends["association"]["correct"], ends["association"]["one_end_only"]), (0, 1))

    def test_attach_faded_recovers_the_detectors_own_faded_place(self):
        from benchmarks.alignment import timed_run
        from changes.tests.scenes import scenes

        before, after, _ = scenes()["moved chair, ghost"]
        event = {"label": "chair", "kind": "moved", "previous_position": [1.5, 0.45, 1.5],
                 "position": [2.8, 0.45, 2.2], "size": [0.5, 0.9, 0.5]}
        run = timed_run([before, after], 100, 1, np.eye(4), np.eye(4), [event], 0.2)
        self.assertEqual(run["evidence"]["sources"], [{"before": None, "after": 0}])
        self.assertIsNone(predicted_endpoints(run["predictions"], run["evidence"]["sources"])[0]["store"])
        self.assertEqual(attach_faded(run, [before, after], np.eye(4)), 1)
        old, new = predicted_endpoints(run["predictions"], run["evidence"]["sources"])
        self.assertEqual((old["store"], old["kind"], new["store"]), ("faded", "missing", "after"))
        points = np.asarray(run["evidence"]["faded"][old["cluster"]])
        np.testing.assert_allclose(points.mean(axis=0), run["predictions"][0]["previous_position"], atol=1e-3)
        detection, association = score_endpoints([event], [old, new], [True, True], 0.2)
        self.assertEqual((detection["hits"], association["correct"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
