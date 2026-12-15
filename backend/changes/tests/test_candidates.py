import unittest

import numpy as np

from changes import compare
from changes.alignment import Alignment, AlignmentError
from changes.candidates import find_candidates
from changes.tests.room import model, sample_room


class CandidateTests(unittest.TestCase):
    def test_unchanged_room_from_independent_samples(self):
        self.assertEqual(compare(model(sample_room(1)), model(sample_room(2))), [])

    def test_added_object_and_reverse_comparison(self):
        centre = np.array([2.5, 1.2, 2.5])
        offsets = np.random.default_rng(3).uniform(-0.22, 0.22, (80, 3))
        before = model(sample_room(1))
        after_world = np.vstack((sample_room(2), centre + offsets))
        # The second reconstruction has its own origin and scale.
        shift = np.array([6, -2, 4])
        after = model((after_world - shift) / 2)

        for first, second, kind, expected in (
            (before, after, "new", centre),
            (after, before, "missing", (centre - shift) / 2),
        ):
            with self.subTest(kind=kind):
                changes = compare(first, second)
                self.assertEqual([change.kind for change in changes], [kind])
                np.testing.assert_allclose(changes[0].position, expected, atol=0.15)

    def test_separate_regions_and_isolated_noise(self):
        room = sample_room(4)
        offsets = np.random.default_rng(5).uniform(-0.2, 0.2, (50, 3))
        after = np.vstack((room, offsets + [1, 1, 1], offsets + [5, 2, 2], [[9, 9, 9]]))
        identity = Alignment(1.0, np.eye(3), np.zeros(3))
        changes = find_candidates(model(room), model(after), identity)
        self.assertEqual([change.kind for change in changes], ["new", "new"])
        centres = sorted(change.position for change in changes)
        np.testing.assert_allclose(centres, [[1, 1, 1], [5, 2, 2]], atol=0.1)

    def test_alignment_failure_propagates(self):
        with self.assertRaises(AlignmentError):
            compare(model(sample_room(1)), model(np.empty((0, 3))))
