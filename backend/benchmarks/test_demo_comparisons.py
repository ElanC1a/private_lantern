"""The shipped demo comparisons match the current code (benchmarks/demo_comparisons.py).

If this fails after a change to alignment or change detection, check the new results are right
(benchmarks/alignment.py), then rewrite the shipped files:
    .venv/bin/python -m benchmarks.demo_comparisons --write
"""

import copy
import json
import unittest

from benchmarks import demo_comparisons as demo


class ShippedDemoComparisonTests(unittest.TestCase):
    def test_shipped_files_match_the_code(self):
        self.assertEqual(demo.check(), [])


class DifferenceTests(unittest.TestCase):
    def setUp(self):
        self.shipped = json.loads(demo._paths("seminar-room")["comparison"].read_text())
        self.changes = copy.deepcopy(self.shipped["changes"])
        self.transform = copy.deepcopy(self.shipped["after_to_before"])
        counts = {kind: sum(c["kind"] == kind for c in self.changes) for kind in demo.KINDS}
        self.summary = {"changes": counts}

    def differences(self):
        return demo._differences("seminar-room", self.shipped, self.changes, self.transform, self.summary)

    def test_identical_results_pass(self):
        self.assertEqual(self.differences(), [])

    def test_a_change_more_is_stale(self):
        self.changes.append({"kind": "new", "position": [0.0, 0.0, 0.0], "previous_position": None})
        self.assertTrue(any("comparison.json" in d for d in self.differences()))
        self.assertTrue(any("demoRooms.json" in d for d in self.differences()))

    def test_a_moved_position_is_stale(self):
        self.changes[0]["position"] = [p + 0.01 for p in self.changes[0]["position"]]
        self.assertEqual(len(self.differences()), 1)

    def test_another_label_is_stale(self):
        self.changes[0]["label"] = "Something else"
        self.assertIn("label", self.differences()[0])

    def test_another_transform_is_stale(self):
        self.transform["scale"] += 0.01
        self.assertIn("after_to_before.scale", self.differences()[0])


if __name__ == "__main__":
    unittest.main()
