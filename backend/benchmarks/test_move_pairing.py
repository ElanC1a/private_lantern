import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from benchmarks.move_pairing import endpoint_score, evaluate_case, load_real
from changes.tests.room import sample_room
from changes.tests.test_matching import _object

SIZE = [0.5, 1.0, 0.5]
EVENTS = [
    {"label": "chair A", "kind": "moved", "type": "chair", "previous_position": [0, 0.5, 0], "position": [3, 0.5, 0], "size": SIZE},
    {"label": "chair B", "kind": "moved", "type": "chair", "previous_position": [0, 0.5, 3], "position": [3, 0.5, 3], "size": SIZE},
    {"label": "crate", "kind": "new", "position": [-3, 0.3, 0], "size": SIZE},
]


def moved(old, new):
    return {"kind": "moved", "previous_position": old, "position": new}


class EndpointScoreTests(unittest.TestCase):
    def test_correct_links(self):
        score = endpoint_score(EVENTS, [moved([0, 0.5, 0], [3, 0.5, 0]), moved([0, 0.5, 3], [3, 0.5, 3]),
                                        {"kind": "new", "position": [-3, 0.3, 0]}], 0.2)
        self.assertEqual((score["hits"], score["misses"], score["false_alarms"]), (5, 0, 0))
        self.assertEqual(score["links"], {"correct": 2, "wrong": 0, "swapped_identical": 0})
        self.assertEqual(score["moves"]["paired"], 2)

    def test_swapped_identical_links_keep_endpoint_hits(self):
        score = endpoint_score(EVENTS, [moved([0, 0.5, 0], [3, 0.5, 3]), moved([0, 0.5, 3], [3, 0.5, 0])], 0.2)
        self.assertEqual((score["hits"], score["misses"], score["false_alarms"]), (4, 1, 0))
        self.assertEqual(score["links"], {"correct": 0, "wrong": 2, "swapped_identical": 2})
        self.assertEqual(score["moves"]["wrong"], 2)

    def test_split_and_one_end(self):
        score = endpoint_score(EVENTS, [{"kind": "missing", "position": [0, 0.5, 0]}, {"kind": "new", "position": [3, 0.5, 0]},
                                        {"kind": "missing", "position": [0, 0.5, 3]}, {"kind": "new", "position": [9, 0.5, 9]}], 0.2)
        self.assertEqual((score["hits"], score["misses"], score["false_alarms"]), (3, 2, 1))
        self.assertEqual(score["moves"], {"paired": 0, "wrong": 0, "split": 1, "one_end": 1, "none": 0})

    def test_link_to_a_false_alarm_is_wrong(self):
        score = endpoint_score(EVENTS, [moved([0, 0.5, 0], [9, 0.5, 9])], 0.2)
        self.assertEqual(score["links"]["wrong"], 1)
        self.assertEqual(score["moves"]["wrong"], 1)
        self.assertEqual(score["false_alarms"], 1)

    def test_a_link_end_wins_a_tie_with_a_fragment(self):
        # A floor fragment and the link's end both lie inside the destination box.
        score = endpoint_score(EVENTS, [{"kind": "new", "position": [3.1, 0.0, 0]}, moved([0, 0.5, 0], [3, 0.5, 0])], 0.2)
        self.assertEqual(score["links"]["correct"], 1)
        self.assertEqual(score["false_alarms"], 1)

    def test_side_matters(self):
        score = endpoint_score(EVENTS, [{"kind": "new", "position": [0, 0.5, 0]}], 0.2)
        self.assertEqual((score["hits"], score["false_alarms"]), (0, 1))


class RealPairTests(unittest.TestCase):
    def test_a_truth_file_with_positions_is_scored_in_metres(self):
        # A room in units of half a metre; the object goes from one place to another.
        old, new = np.array([1.4, 1.3, 1.6]), np.array([3.0, 1.4, 2.8])
        scans = {"a": np.vstack((sample_room(1), _object(10) + old)), "b": np.vstack((sample_room(2), _object(10) + new))}
        truth = {"room": "test", "scans": {"before": ["a"], "after": ["b"]}, "to_metres": 0.5,
                 "changes": [{"kind": "moved", "label": "box", "previous_position": old.tolist(), "position": new.tolist(),
                              "size": [0.4, 0.3, 0.2]}]}
        with tempfile.TemporaryDirectory() as folder:
            for name, points in scans.items():
                (Path(folder) / name).mkdir()
                (Path(folder) / name / "room_model.json").write_text(json.dumps({"points": points.tolist()}))
            (Path(folder) / "truth.json").write_text(json.dumps(truth))
            case = load_real(Path(folder) / "truth.json", folder)
        self.assertFalse(case["metric"])
        np.testing.assert_allclose(case["events"][0]["position"], 0.5 * new)
        for reverse in (False, True):
            row, _, _ = evaluate_case("real:test", case, iterations=100, margin=0.2, variants=["baseline"], reverse=reverse)
            summary = row["variants"]["baseline"]
            self.assertEqual((summary["hits"], summary["misses"], summary["link_correct"], summary["link_wrong"]), (2, 0, 1, 0))
            self.assertFalse(row["forced_alignment"])


if __name__ == "__main__":
    unittest.main()
