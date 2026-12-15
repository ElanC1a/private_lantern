"""The comparison's rules that came after point errors (changes/README.md: C1, M1, M2, P1). They were
switches until 9 Dec 2026; only the floor plane still is one, and its off side is tested here too."""

import unittest

import numpy as np

from changes import compare
from changes.alignment import Alignment
from changes.candidates import find_clusters, metric_cell
from changes.matching import match_moves
from changes.names import NamedObject, size_name, twin_label
from changes.options import CompareOptions
from changes.planes import find_floor
from changes.tests.scenes import IDENTITY, _box, _plain, dense_room, scenes

NO_FLOOR_PLANE = CompareOptions(floor_plane=False)


def kinds(changes):
    return [change.kind for change in changes]


class MetricCellTests(unittest.TestCase):
    """C1: the cell of a metric pair from spacing and noise, not from the room's radius."""

    def test_from_spacing_and_noise_within_bounds(self):
        room, other = dense_room(1), dense_room(2)
        spacing_cell = metric_cell(room, other, 0.0)
        self.assertGreater(spacing_cell, 0.03)
        self.assertLess(spacing_cell, 0.25)
        self.assertAlmostEqual(metric_cell(room, other, 0.05), 0.2)  # CELL_NOISES x the noise, once larger
        self.assertEqual(metric_cell(room, other, 1.0), 0.25)
        self.assertAlmostEqual(metric_cell(room, other, 0.05, radius=3.0), 0.09)  # never above 3% of the radius

    def test_only_for_metric_pairs(self):
        # A 28 x 16 m hall: 3% of its radius is about 50 cm.
        before, after = _plain(4 * dense_room(1)), _plain(4 * dense_room(2))
        points = 4 * np.vstack((dense_room(1), dense_room(2)))
        unique = np.unique(points, axis=0)
        radius = np.quantile(np.linalg.norm(unique - np.median(unique, axis=0), axis=1), 0.9)
        classic = find_clusters(before, after, IDENTITY, metric=False)
        self.assertAlmostEqual(classic.cell, 0.03 * radius, places=6)
        metric = find_clusters(before, after, IDENTITY, metric=True)
        self.assertEqual(metric.cell, 0.25)

    def test_a_small_room_keeps_a_small_crate_apart_from_the_floor_patches(self):
        # In a 4 m room in metres, 3 % of the radius and the spacing-based cell are close; the
        # crate is found either way (the rule must not lose what was found before).
        crate = _box(3, (0.3, 0.3, 0.3), (3.5, 0, 2.0))
        before, after = _plain(dense_room(1)), _plain(np.vstack((dense_room(2), crate)))
        self.assertEqual(kinds(compare(before, after, after_to_before=IDENTITY, metric=True)), ["new"])


class FloorPlaneTests(unittest.TestCase):
    """C1: unmatched points on the floor both scans saw are not a change."""

    def mirrored(self):
        """The after scan's glossy floor mirrors part of the room below it (finding 18): a patch of
        points 20-40 cm under the floor."""
        rng = np.random.default_rng(1)
        mirror = np.c_[rng.uniform(2, 4, 300), rng.uniform(-0.4, -0.2, 300), rng.uniform(1, 3, 300)]
        return np.vstack((dense_room(2), mirror))

    def test_finds_the_floor_per_column(self):
        tiered = dense_room(1)
        tiered[tiered[:, 0] > 4, 1] += 0.5  # a raised tier at the far end, as in a lecture hall
        floor = find_floor(tiered, tiered, 0.08)
        self.assertEqual(floor.band, 0.08)
        on_floor = np.array([[1.0, 0.05, 2.0], [6.0, 0.55, 2.0]])  # 5 cm over the floor, and over the tier
        above = np.array([[1.0, 0.2, 2.0], [6.0, 0.7, 2.0]])  # 20 cm over them
        np.testing.assert_array_equal(floor.contains(on_floor), [True, True])
        np.testing.assert_array_equal(floor.contains(above), [False, False])
        self.assertEqual(find_floor(tiered, tiered, 0.3).band, 0.1)  # at most 10 cm

    def test_mirror_below_the_floor_is_not_a_change(self):
        before, after = _plain(dense_room(1)), _plain(self.mirrored())
        self.assertTrue(compare(before, after, after_to_before=IDENTITY, options=NO_FLOOR_PLANE, metric=True))
        self.assertEqual(compare(before, after, after_to_before=IDENTITY, metric=True), [])

    def test_floor_hidden_by_a_new_object_is_not_a_change(self):
        # The after scan has a new crate and, under it and in its shadow behind it, no floor: the
        # before scan's floor there would be a flat "missing" patch next to it.
        crate = _box(4, (0.6, 0.6, 0.6), (2.5, 0, 2.0))
        after = dense_room(2)
        hidden = (np.abs(after[:, 1]) < 1e-9) & (np.abs(after[:, 0] - 2.9) < 0.7) & (np.abs(after[:, 2] - 2.0) < 0.7)
        before, after = _plain(dense_room(1)), _plain(np.vstack((after[~hidden], crate)))
        self.assertIn("missing", kinds(compare(before, after, after_to_before=IDENTITY, options=NO_FLOOR_PLANE, metric=True)))
        changes = compare(before, after, after_to_before=IDENTITY, metric=True)
        self.assertEqual(kinds(changes), ["new"])
        np.testing.assert_allclose(np.asarray(changes[0].position)[[0, 2]], [2.5, 2.0], atol=0.15)


class PartialMoveTests(unittest.TestCase):
    """M1: a fragment, or a ghost left behind, still makes one move; look-alikes are not guessed."""

    def run_scene(self, name):
        before, after, transform = scenes()[name]
        return compare(before, after, after_to_before=transform, metric=True)

    def test_fragment_and_ghost_are_one_move(self):
        for name in ("moved chair, fragment", "moved chair, ghost"):
            with self.subTest(scene=name):
                changes = self.run_scene(name)
                self.assertEqual(kinds(changes), ["moved"])
                np.testing.assert_allclose(np.asarray(changes[0].previous_position)[[0, 2]], [1.5, 1.5], atol=0.2)
                np.testing.assert_allclose(np.asarray(changes[0].position)[[0, 2]], [2.8, 2.2], atol=0.25)

    def test_look_alike_crates_are_not_guessed(self):
        self.assertEqual(sorted(kinds(self.run_scene("two crates"))), ["missing", "missing", "new"])

    def test_a_fragment_far_away_stays_gone_and_new(self):
        before = np.vstack((dense_room(1), _box(1, (0.5, 0.9, 0.5), (1.0, 0, 1.0))))
        fragment = _box(5, (0.5, 0.9, 0.5), (4.5, 0, 3.0))
        fragment = fragment[fragment[:, 1] > 0.6]
        after = np.vstack((dense_room(2), fragment))  # 3.9 m away: beyond MAX_PARTIAL_MOVE
        changes = compare(_plain(before), _plain(after), after_to_before=IDENTITY, metric=True)
        self.assertEqual(sorted(kinds(changes)), ["missing", "new"])

    def test_a_smaller_copy_of_the_shape_is_no_fragment(self):
        # The same shape at half the size, sampled with as many points: denser, so not a part of it.
        rng = np.random.default_rng(0)
        side = rng.uniform([-0.36, -0.24, -0.18], [0.36, 0.24, -0.18], (75, 3))
        top = rng.uniform([-0.36, 0.24, -0.18], [0.36, 0.24, 0.18], (55, 3))
        shape = np.vstack((side, top))
        self.assertEqual(kinds(match_moves([shape], [shape * 2 + [1.5, 0, 0]])), ["missing", "new"])

    def test_a_fragment_nearby_is_a_move(self):
        rng = np.random.default_rng(0)
        whole = rng.uniform([0, 0, 0], [0.5, 0.9, 0.5], (200, 3))
        part = whole[whole[:, 1] > 0.5] + [1.0, 0, 0]
        self.assertEqual(kinds(match_moves([whole], [part])), ["moved"])


class UncertainGapFillTests(unittest.TestCase):
    """M2: a change made mostly of gap fill is reported as uncertain instead of dropped."""

    def test_move_into_gap_fill_is_an_uncertain_move(self):
        before, after, transform = scenes()["moved into gap fill"]
        found = find_clusters(before, after, transform, metric=True)
        self.assertEqual((len(found.missing), len(found.new)), (1, 1))
        self.assertGreater(found.new_gap[0], 0.5)  # its new place is gap fill: kept, not dropped
        # Its points are 10 cm off (and count as 20, GAP_ERROR_SCALE): the lower part of the chair
        # is within that of the floor, so the exact shape test fails; as a fragment it pairs.
        changes = compare(before, after, after_to_before=transform, metric=True)
        self.assertEqual([(c.kind, c.uncertain) for c in changes], [("moved", True)])

    def test_core_changes_stay_certain(self):
        before, after, transform = scenes()["moved chair"]
        changes = compare(before, after, after_to_before=transform, metric=True)
        self.assertEqual(kinds(changes), ["moved"])
        self.assertFalse(changes[0].uncertain)


class NameTests(unittest.TestCase):
    """P1: changes are named by size, or by the twin's class."""

    def test_size_classes_in_metres(self):
        crate, chair, table = (_box(1, size, (0, 0, 0)) for size in ((0.3, 0.3, 0.3), (0.5, 0.9, 0.5), (1.8, 0.75, 0.8)))
        self.assertEqual([size_name(points, 1.0) for points in (crate, chair, table)],
                         ["Small item", "Chair-sized object", "Large object"])
        self.assertEqual(size_name(crate * 4, 4.0), "Small item")  # in units of a quarter metre

    def test_compare_names_by_size_and_keeps_a_move_named_by_its_larger_end(self):
        before, after, transform = scenes()["moved chair, fragment"]
        changes = compare(before, after, after_to_before=transform, metric=True)
        self.assertEqual([(c.kind, c.label) for c in changes], [("moved", "Chair-sized object")])

    def test_twin_label_wins_where_the_twin_named_the_object(self):
        before, after, transform = scenes()["moved chair, scaled and turned"]
        plain = compare(before, after, after_to_before=transform, metric=True)
        self.assertEqual([c.label for c in plain], ["Chair-sized object"])
        chair = NamedObject("chair", (1.5, 0.45, 1.5), (0.5, 0.9, 0.5))
        elsewhere = NamedObject("sofa", (5.0, 0.45, 3.0), (2.0, 0.9, 0.9))
        named = compare(before, after, after_to_before=transform, metric=True, named=([chair, elsewhere], []))
        self.assertEqual([c.label for c in named], ["Chair"])

    def test_after_scan_objects_are_placed_in_the_before_frame(self):
        turned = Alignment(2.0, np.eye(3), np.array([1.0, 0.0, 0.0]))
        lamp = NamedObject("lamp", (1.0, 0.5, 1.0), (0.3, 1.0, 0.3)).placed(turned)
        self.assertEqual(lamp.centre, (3.0, 1.0, 2.0))
        self.assertEqual(twin_label((3.1, 1.0, 2.0), [lamp], 1.0), "Lamp")
        self.assertIsNone(twin_label((4.0, 1.0, 2.0), [lamp], 1.0))


if __name__ == "__main__":
    unittest.main()
