"""Synthetic alignment checks. From backend/: python -m unittest discover -s changes/tests"""

import unittest

import numpy as np

from changes.alignment import AlignmentError, align
from changes.tests.room import model as _model, sample_room as _room
from models import RoomModel


class AlignmentTests(unittest.TestCase):
    def test_recovers_after_to_before_on_independent_samples(self):
        before = _room(1)
        after = _room(2)
        # Generate the expected transform independently of the alignment implementation.
        yaw = np.deg2rad(112)
        c, s = np.cos(yaw), np.sin(yaw)
        rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        scale = 2.4
        shift = np.array([8, -3, 5])
        after_local = ((after - shift) @ rotation) / scale

        result = align(_model(before), _model(after_local))

        # The same physical landmarks must project back to their before-scan coordinates.
        landmarks = np.array([[0, 0, 0], [7, 0, 4], [4, 1.6, 2]])
        landmarks_after = ((landmarks - shift) @ rotation) / scale
        np.testing.assert_allclose(result.apply(landmarks_after), landmarks, atol=0.12)
        self.assertAlmostEqual(result.scale / scale, 1.0, delta=0.025)

    def test_rejects_a_scan_covering_only_a_floor_patch(self):
        floor_patch = np.random.default_rng(3).uniform([2, 0, 1], [3, 0, 2], (400, 3))
        with self.assertRaisesRegex(AlignmentError, "shared structure"):
            align(_model(_room(4)), _model(floor_patch))

    def test_rejects_indistinguishable_orientations(self):
        half_room = _room(5) - [3.5, 0, 2]
        symmetric = _model(np.vstack([half_room, half_room * [-1, 1, -1]]))
        with self.assertRaisesRegex(AlignmentError, "Multiple placements"):
            align(symmetric, symmetric)

    def test_rejects_empty_cloud(self):
        with self.assertRaises(AlignmentError):
            align(_model(_room(6)), RoomModel(points=[]))
