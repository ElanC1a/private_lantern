import unittest

import numpy as np

from changes import compare
from changes.matching import match_moves
from changes.tests.room import model, sample_room


def _object(seed):
    """Two adjoining surfaces of an upright asymmetric object."""
    rng = np.random.default_rng(seed)
    side = rng.uniform([-0.36, -0.24, -0.18], [0.36, 0.24, -0.18], (75, 3))
    top = rng.uniform([-0.36, 0.24, -0.18], [0.36, 0.24, 0.18], (55, 3))
    points = np.vstack((side, top))
    return points - points.mean(axis=0)


class MatchingTests(unittest.TestCase):
    def test_compare_reports_both_positions_in_before_frame(self):
        room = sample_room(1)
        previous = np.array([1.4, 1.3, 1.6])
        current = np.array([3.0, 1.4, 2.8])
        quarter_turn = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])
        before = np.vstack((room, _object(10) + previous))
        after = np.vstack((room, _object(20) @ quarter_turn + current))
        after_local = (after - [6, -2, 4]) / 2

        changes = compare(model(before), model(after_local))

        self.assertEqual([change.kind for change in changes], ["moved"])
        np.testing.assert_allclose(changes[0].previous_position, previous, atol=0.12)
        np.testing.assert_allclose(changes[0].position, current, atol=0.12)

    def test_competing_matches_stay_separate_in_either_direction(self):
        room = sample_room(1)
        single = model(np.vstack((room, _object(10) + [1.4, 1.3, 1.6])))
        double = model(np.vstack((room, _object(10) + [3, 1.4, 2.8], _object(10) + [5.6, 1.3, 2])))
        for before, after, expected in (
            (single, double, ["missing", "new", "new"]),
            (double, single, ["missing", "missing", "new"]),
        ):
            with self.subTest(expected=expected):
                self.assertCountEqual([c.kind for c in compare(before, after)], expected)

    def test_different_sizes_and_shapes_stay_separate(self):
        old = _object(10)
        # Turning this asymmetric shape upside down preserves its principal spreads.
        # It still has different geometry under every upright rotation.
        for different in (old * 2, old * [1, -1, 1]):
            with self.subTest(extent=np.ptp(different, axis=0)):
                changes = match_moves([old], [different + [2, 0, 0]])
                self.assertEqual([c.kind for c in changes], ["missing", "new"])

    def test_one_move_preserves_an_unrelated_addition(self):
        old = _object(10)
        changes = match_moves([old], [old * 2 + [1, 0, 0], old + [2, 0, 0]])
        self.assertEqual([c.kind for c in changes], ["moved", "new"])
        np.testing.assert_allclose(changes[0].position, [2, 0, 0], atol=1e-8)
        np.testing.assert_allclose(changes[1].position, [1, 0, 0], atol=1e-8)
