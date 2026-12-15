"""Alignment of metric pairs (two AR scans: metres, +y up), alignment.fit_metric."""

import unittest

import numpy as np

from changes.alignment import METRIC_MARGIN, AlignmentError, _rotation, _yaw_search, align, fit_metric
from changes.tests.room import model, sample_room


def dense_room(seed):
    """sample_room's floor, two walls and cabinet at about AR spacing (~10 cm)."""
    return np.vstack([sample_room(seed * 10 + k) for k in range(5)])


def box_room(seed, size=(6.0, 3.0, 4.0), count=8000):
    """Floor and four walls of a plain rectangular room: the same turned by 180 degrees."""
    rng = np.random.default_rng(seed)
    x, y, z = size
    patches = [((0, 0, 0), (x, 0, z)), ((0, 0, 0), (0, y, z)), ((x, 0, 0), (x, y, z)),
               ((0, 0, 0), (x, y, 0)), ((0, 0, z), (x, y, z))]
    return np.vstack([rng.uniform(low, high, (count // 5, 3)) for low, high in patches]) - [x / 2, 0, z / 2]


def crate(centre, seed):
    """A 40 cm box's top and sides, sampled every few centimetres."""
    rng = np.random.default_rng(seed)
    faces = [((-0.2, 0.4, -0.2), (0.2, 0.4, 0.2)), ((-0.2, 0, -0.2), (0.2, 0.4, -0.2)), ((-0.2, 0, 0.2), (0.2, 0.4, 0.2)),
             ((-0.2, 0, -0.2), (-0.2, 0.4, 0.2)), ((0.2, 0, -0.2), (0.2, 0.4, 0.2))]
    return np.vstack([rng.uniform(low, high, (150, 3)) for low, high in faces]) + centre


def into_after_frame(points, yaw_degrees, shift):
    """The after scan's own coordinates when after_to_before is turn by `yaw_degrees`, then `shift`."""
    return (points - np.asarray(shift)) @ _rotation(np.radians(yaw_degrees))


LANDMARKS = np.array([[0, 0, 0], [7, 0, 4], [4, 1.6, 2], [0, 3, 4]], float)


class MetricAlignmentTests(unittest.TestCase):
    def assert_places(self, result, yaw_degrees, shift, atol=0.05):
        np.testing.assert_allclose(result.apply(into_after_frame(LANDMARKS, yaw_degrees, shift)), LANDMARKS, atol=atol)

    def test_recovers_yaw_and_shift_and_keeps_scale_one(self):
        shift = [8, 0.05, 5]
        after = into_after_frame(dense_room(2), 112, shift)
        result = align(model(dense_room(1)), model(after), metric=True)
        self.assertEqual(result.scale, 1.0)
        self.assert_places(result, 112, shift)

    def test_yaw_search_reaches_every_yaw(self):
        # stuz2's right placement (51 degrees, a 9.6 m shift) was never reached from the 16 yaw
        # seeds of the classic path (changes/README.md, finding 2).
        before = model(dense_room(1))
        for yaw in (51, 173, -97):
            with self.subTest(yaw=yaw):
                after = into_after_frame(dense_room(2), yaw, [-9.33, 0, 2.38])
                result = align(before, model(after), metric=True)
                self.assert_places(result, yaw, [-9.33, 0, 2.38])

    def test_yaw_search_starts_near_the_right_yaw(self):
        before, after = dense_room(1), into_after_frame(dense_room(2), 51, [-9.33, 0, 2.38])
        starts = _yaw_search(before[:, [0, 2]], after[:, [0, 2]])
        errors = [abs((np.degrees(yaw) - 51 + 180) % 360 - 180) for yaw, _ in starts]
        self.assertLess(min(errors), 3)

    def test_tolerance_follows_the_measured_noise(self):
        before = model(dense_room(1))
        clean = fit_metric(before, model(into_after_frame(dense_room(2), 30, [1, 0, 2])))
        self.assertEqual(clean.tolerance, 0.10)  # at least 10 cm
        noisy_points = dense_room(2) + np.random.default_rng(7).normal(0, 0.06, (len(dense_room(2)), 3))
        noisy = fit_metric(before, model(into_after_frame(noisy_points, 30, [1, 0, 2])))
        self.assertGreater(noisy.tolerance, 0.15)  # three times the noise, at most 30 cm
        self.assertLessEqual(noisy.tolerance, 0.30)
        self.assertFalse(noisy.error)
        self.assert_places(noisy.alignment, 30, [1, 0, 2], atol=0.08)

    def test_part_of_the_room_aligns_or_is_refused_never_misplaced(self):
        after = dense_room(2)
        after = after[after[:, 0] > 3]  # the after scan saw only the far half of the room
        fit = fit_metric(model(dense_room(1)), model(into_after_frame(after, 140, [2, 0, -3])))
        if not fit.error:
            self.assert_places(fit.alignment, 140, [2, 0, -3], atol=0.08)

    def test_refuses_a_room_that_fits_turned_around(self):
        with self.assertRaisesRegex(AlignmentError, "Multiple placements"):
            align(model(box_room(1)), model(into_after_frame(box_room(2), 20, [1, 0, 1])), metric=True)

    def test_a_moved_object_does_not_decide_a_symmetric_room(self):
        # Finding 3: one injected object let a pair the shape cannot decide pass at a wrong placement.
        before = np.vstack((box_room(1), crate([1.5, 0, 0.8], 1)))
        after = np.vstack((box_room(2), crate([-0.4, 0, -1.1], 2)))
        fit = fit_metric(model(before), model(into_after_frame(after, 20, [1, 0, 1])))
        self.assertEqual(fit.reason, "no margin")
        self.assertLess(fit.margin, METRIC_MARGIN)

    def test_refuses_a_scan_covering_only_a_floor_patch(self):
        floor_patch = np.random.default_rng(3).uniform([2, 0, 1], [3, 0, 2], (400, 3))
        with self.assertRaisesRegex(AlignmentError, "shared structure"):
            align(model(dense_room(4)), model(floor_patch), metric=True)

    def test_refuses_when_the_floors_do_not_line_up(self):
        # Only the upper walls in the after scan: the walls fit, but its lowest points are 1 m
        # above the before scan's floor.
        after = dense_room(2)
        after = after[after[:, 1] > 1.0]
        fit = fit_metric(model(dense_room(1)), model(into_after_frame(after, 60, [0.5, 0, 0.5])))
        self.assertEqual(fit.reason, "floors apart")
        self.assertGreater(fit.floor_gap, 0.5)

    def test_rejects_empty_cloud(self):
        with self.assertRaises(AlignmentError):
            align(model(dense_room(6)), model(np.zeros((0, 3))), metric=True)


class ClassicPairTests(unittest.TestCase):
    def test_classic_pairs_keep_their_own_scale(self):
        before = model(sample_room(1))
        after = model(into_after_frame(sample_room(2), 112, [8, -3, 5]) / 2.4)  # classic: own scale
        self.assertNotAlmostEqual(align(before, after).scale, 1.0, places=2)


if __name__ == "__main__":
    unittest.main()
