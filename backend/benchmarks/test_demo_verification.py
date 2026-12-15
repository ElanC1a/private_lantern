"""What per-end verification of the example comparisons keeps (benchmarks/demo_verification.py)."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from benchmarks import demo_verification
from models import Change


class KeptEndsTests(unittest.TestCase):
    def run_with(self, confirmed):
        """Verify one move (missing cluster 0 -> new cluster 0) and one new change (cluster 1);
        `confirmed`: the (kind, cluster size) pairs the verifier confirms."""
        changes = [Change(kind="moved", position=[1, 0, 1], previous_position=[0, 0, 0], label="Chair-sized object"),
                   Change(kind="new", position=[3, 0, 3], label="Small item")]
        found = SimpleNamespace(missing=[np.zeros((5, 3))], new=[np.zeros((6, 3)), np.zeros((7, 3))], faded=[])
        trace = SimpleNamespace(sources=[(0, 0), (None, 1)], faded={})

        def verify(points, kind, context, variant):
            return {"status": "confirmed" if (kind, len(points)) in confirmed else "uncertain"}

        with patch.object(demo_verification, "demo_walk_poses", return_value=(None, None)), \
             patch.object(demo_verification, "fit_camera_path", return_value=(1.0, np.eye(3), np.zeros(3))), \
             patch.object(demo_verification, "make_context", return_value={}), \
             patch.object(demo_verification, "verify_cluster", side_effect=verify):
            transform = SimpleNamespace(scale=1.0, rotation=np.eye(3), translation=np.zeros(3))
            return demo_verification.verified("seminar-room", {"before": None, "after": None}, {"before": [], "after": []}, transform, changes, trace, found)

    def test_a_move_with_both_ends_confirmed_stays_a_move(self):
        kept = self.run_with({("missing", 5), ("new", 6), ("new", 7)})
        self.assertEqual([c.kind for c in kept], ["moved", "new"])

    def test_a_move_keeps_the_end_that_was_confirmed(self):
        old_end = self.run_with({("missing", 5)})
        self.assertEqual([(c.kind, c.position, c.previous_position) for c in old_end], [("missing", (0, 0, 0), None)])
        new_end = self.run_with({("new", 6)})
        self.assertEqual([(c.kind, c.position, c.previous_position) for c in new_end], [("new", (1, 0, 1), None)])

    def test_unconfirmed_changes_are_left_out(self):
        self.assertEqual(self.run_with(set()), [])


if __name__ == "__main__":
    unittest.main()
