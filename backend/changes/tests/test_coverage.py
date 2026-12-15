import unittest

import numpy as np

from changes.alignment import Alignment
from changes.candidates import candidate_clusters
from changes.tests.room import model, sample_room

IDENTITY = Alignment(1.0, np.eye(3), np.zeros(3))
CABINET = (np.array([4, 0, 2]), np.array([5, 1.6, 3]))


def crate(centre, seed):
    """A 0.5 m box of points, off the floor: the synthetic floor is too sparse to tell a low crate from it."""
    return np.asarray(centre) + np.random.default_rng(seed).uniform(-0.25, 0.25, (120, 3))


def outside(points, low, high):
    """The points whose floor position (x, z) is outside the box low..high."""
    plan = points[:, [0, 2]]
    return points[~np.all((plan >= low) & (plan <= high), axis=1)]


def without_cabinet(points):
    low, high = CABINET
    inside = np.all((points >= low - 1e-9) & (points <= high + 1e-9), axis=1) & (points[:, 1] > 1e-9)
    return points[~inside]


def kinds(before, after, shared_only=True):
    missing, new = candidate_clusters(model(before), model(after), IDENTITY, shared_only=shared_only)
    return ["missing"] * len(missing) + ["new"] * len(new)


class SharedAreaTests(unittest.TestCase):
    def test_part_only_one_scan_reached_reports_nothing(self):
        # The after walk stopped at x = 4: the far end of the room, and a crate standing there,
        # were never filmed. Nothing in that end is a change.
        before = np.vstack((sample_room(1), crate((6.2, 1.2, 2.0), 2)))
        after = sample_room(2)
        after = after[after[:, 0] < 4]
        self.assertNotEqual(kinds(before, after, shared_only=False), [], "without the guard the unseen end shows up")
        self.assertEqual(kinds(before, after), [])

    def test_change_inside_the_shared_area_is_kept(self):
        before = np.vstack((sample_room(1), crate((2.0, 1.2, 2.0), 2)))
        after = sample_room(2)
        after = after[after[:, 0] < 4]
        self.assertEqual(kinds(before, after), ["missing"])

    def test_removed_cabinet_over_a_sparse_floor_is_kept(self):
        # The after scan has no floor points where the cabinet stood and around it (a sparse
        # floor): that gap is small, so it counts as seen by both.
        before = sample_room(1)
        after = outside(without_cabinet(sample_room(2)), (3.9, 1.9), (5.1, 3.1))
        self.assertEqual(kinds(before, after), ["missing"])

    def test_small_strip_only_one_scan_reached_counts_as_shared(self):
        # The after walk went 0.4 m less far along the long wall. A crate in that strip is
        # still compared: a small patch, not a part of the room the after scan missed.
        before = np.vstack((sample_room(1), crate((6.8, 1.2, 2.0), 2)))
        after = sample_room(2)
        after = after[after[:, 0] < 6.6]
        self.assertIn("missing", kinds(before, after))

    def test_unchanged_room_seen_from_both_sides_has_no_changes(self):
        self.assertEqual(kinds(sample_room(1), sample_room(2)), [])


if __name__ == "__main__":
    unittest.main()
