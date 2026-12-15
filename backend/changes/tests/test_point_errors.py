"""Point errors and tiers (AR gap fill) in the comparison (a switch, CHANGES_POINT_ERRORS, until
9 Dec 2026; always used now)."""

import unittest

import numpy as np

from changes.alignment import Alignment, align
from changes.candidates import candidate_clusters, find_clusters, pair_noise
from changes.options import point_info
from changes.tests.room import sample_room
from models import RoomModel

IDENTITY = Alignment(1.0, np.eye(3), np.zeros(3))


class TieredModel(RoomModel):
    """RoomModel with the per-point fields of AR reconstructions with gap fill."""

    point_errors: list[float] | None = None
    point_tiers: list[int] | None = None


def tiered(points, errors=None, tiers=None):
    return TieredModel(points=np.asarray(points).tolist(),
                       point_errors=None if errors is None else list(map(float, errors)),
                       point_tiers=None if tiers is None else list(map(int, tiers)))


def plain(points):
    return RoomModel(points=np.asarray(points).tolist())


def dense_room(seed):
    """sample_room's floor, walls and cabinet with five times the points: spacing ~10 cm, as AR."""
    return np.vstack([sample_room(seed * 10 + k) for k in range(5)])


def long_wall_hole(points):
    """The long wall (z = 0) between x = 2 and 5 below 2 m: where a scan's core saw nothing."""
    return (np.abs(points[:, 2]) < 1e-9) & (points[:, 0] > 2) & (points[:, 0] < 5) & (points[:, 1] < 2)


def gap_filled(seed, error):
    """A scan whose core missed part of the long wall, filled by gap points 1.5 `error` in front of
    the wall (gap fill is less certain, and can be off as a whole), give or take `error` / 3."""
    room = dense_room(seed)
    hole = long_wall_hole(room)
    rng = np.random.default_rng(seed + 100)
    fill = room[hole] + np.c_[np.zeros(hole.sum()), np.zeros(hole.sum()), 1.5 * error + rng.normal(0, error / 3, hole.sum())]
    points = np.vstack((room[~hole], fill))
    errors = np.r_[np.full((~hole).sum(), 0.01), np.full(hole.sum(), error)]
    tiers = np.r_[np.zeros((~hole).sum(), int), np.ones(hole.sum(), int)]
    return points, errors, tiers


def kinds(missing, new):
    return ["missing"] * len(missing) + ["new"] * len(new)


class PointInfoTests(unittest.TestCase):
    def test_errors_and_tiers_follow_the_sorted_points(self):
        points = np.array([[3.0, 0, 0], [1.0, 0, 0], [2.0, 0, 0], [1.0, 0, 0]])
        info = point_info(tiered(points, [0.3, 0.1, 0.2, 0.9], [2, 0, 1, 0]))
        np.testing.assert_array_equal(info.points[:, 0], [1, 2, 3])
        np.testing.assert_array_equal(info.errors, [0.1, 0.2, 0.3])  # the first of a duplicate
        np.testing.assert_array_equal(info.tiers, [0, 1, 2])

    def test_models_without_fields_are_all_core_with_unknown_errors(self):
        info = point_info(plain(sample_room(1)))
        self.assertFalse(info.gap.any())
        self.assertTrue(np.isnan(info.errors).all())

    def test_fields_that_do_not_fit_are_ignored(self):
        info = point_info(tiered(np.eye(3), [0.1], [1, 1, 1, 1]))
        self.assertTrue(np.isnan(info.errors).all())
        self.assertFalse(info.gap.any())


class PairNoiseTests(unittest.TestCase):
    def test_measures_disagreement_across_the_surface_not_spacing(self):
        rng = np.random.default_rng(0)
        first, second = sample_room(1), sample_room(2)
        self.assertLess(pair_noise(first, second), 0.01)  # same surfaces, sparse sampling
        noisy = second + rng.normal(0, 0.05, second.shape)
        self.assertAlmostEqual(pair_noise(first, noisy), 0.05, delta=0.02)

    def test_part_only_one_scan_reached_is_not_noise(self):
        far = sample_room(2) + [0, 0, 0]
        far = np.vstack((far, np.random.default_rng(1).uniform([0, 0, 10], [7, 3, 14], (3000, 3))))
        self.assertLess(pair_noise(sample_room(1), far), 0.01)


class CandidateTests(unittest.TestCase):
    def test_gap_fill_within_its_error_is_not_a_change(self):
        points, errors, tiers = gap_filled(2, 0.12)
        after = tiered(points, errors, tiers)
        self.assertTrue(kinds(*candidate_clusters(plain(dense_room(1)), plain(points), IDENTITY)))
        self.assertEqual(kinds(*candidate_clusters(plain(dense_room(1)), after, IDENTITY)), [])

    def test_blob_of_last_resort_gap_fill_is_not_reported(self):
        # The after scan's gap fill put a blob where the before scan has nothing. Its 25 cm errors
        # count double (GAP_ERROR_SCALE): the blob is within them of the room's surfaces. (A cluster
        # of gap fill beyond its errors is reported as uncertain: test_rules.py.)
        blob = np.random.default_rng(7).uniform([2.0, 0.6, 1.0], [2.6, 1.2, 1.6], (120, 3))
        after = np.vstack((sample_room(2), blob))
        tiers = np.r_[np.zeros(len(after) - len(blob), int), np.full(len(blob), 2)]
        errors = np.r_[np.full(len(after) - len(blob), 0.01), np.full(len(blob), 0.25)]
        as_core = find_clusters(plain(sample_room(1)), plain(after), IDENTITY)
        self.assertEqual((kinds(as_core.missing, as_core.new), as_core.new_gap), (["new"], [0.0]))
        self.assertEqual(kinds(*candidate_clusters(plain(sample_room(1)), tiered(after, errors, tiers), IDENTITY)), [])

    def test_core_object_is_still_found(self):
        crate = np.random.default_rng(3).uniform([2.3, 0.9, 1.3], [2.8, 1.4, 1.8], (120, 3))
        after = np.vstack((sample_room(2), crate))
        errors = np.full(len(after), 0.01)
        tiers = np.zeros(len(after), int)
        missing, new = candidate_clusters(plain(sample_room(1)), tiered(after, errors, tiers), IDENTITY)
        self.assertEqual(kinds(missing, new), ["new"])
        np.testing.assert_allclose(new[0].mean(axis=0), crate.mean(axis=0), atol=0.1)

    def test_gap_fill_covers_the_floor_plan_with_less_weight(self):
        # The after scan saw the far end (x > 4) only as sparse last-resort gap fill. A crate there
        # in the before scan is outside the shared area: one low-weight point per cell is not "seen".
        crate = np.random.default_rng(2).uniform([5.9, 0.95, 1.75], [6.5, 1.45, 2.25], (120, 3))
        before = np.vstack((sample_room(1), crate))
        room = sample_room(2)
        far = room[:, 0] > 4
        rng = np.random.default_rng(4)
        sparse = room[far][rng.random(far.sum()) < 0.1]
        after = np.vstack((room[~far], sparse))
        errors = np.r_[np.full((~far).sum(), 0.01), np.full(len(sparse), 0.25)]
        tiers = np.r_[np.zeros((~far).sum(), int), np.full(len(sparse), 2)]
        def crate_reported(after_model):
            missing, _ = candidate_clusters(plain(before), after_model, IDENTITY)
            return any(np.linalg.norm(cluster.mean(axis=0) - crate.mean(axis=0)) < 0.2 for cluster in missing)

        self.assertTrue(crate_reported(plain(after)))  # as core points, the sparse far end counts as seen
        self.assertFalse(crate_reported(tiered(after, errors, tiers)))


class AlignmentTests(unittest.TestCase):
    def test_fits_core_points_only(self):
        # Most of the after scan is wild gap fill: aligning on it would pull the fit.
        rng = np.random.default_rng(5)
        room = sample_room(2)
        wild = rng.uniform([0, 0, 0], [7, 3, 4], (4 * len(room), 3))
        points = np.vstack((room, wild))
        tiers = np.r_[np.zeros(len(room), int), np.full(len(wild), 2)]
        result = align(plain(dense_room(1)), tiered(points, np.full(len(points), 0.25), tiers))
        self.assertAlmostEqual(result.scale, 1.0, delta=0.02)
        np.testing.assert_allclose(result.translation, 0, atol=0.1)
        np.testing.assert_allclose(result.rotation, np.eye(3), atol=0.02)


if __name__ == "__main__":
    unittest.main()
