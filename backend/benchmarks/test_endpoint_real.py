import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from benchmarks.endpoint_real import pair_events, phone_depth, run_pair, unit_metres
from benchmarks.endpoint_verification import VARIANTS

SHIFT = np.eye(4)
SHIFT[:3, 3] = [10, 0, 0]
"""After-to-before: the after scan's origin lies 10 m along x in the before scan."""


def change(kind, **fields):
    return {"kind": kind, "label": "box", "position": None, "previous_position": None, "size": None,
            "after_position": None, **fields}


class PairEventsTests(unittest.TestCase):
    def test_new_place_in_after_coordinates_is_brought_over_by_the_runs_alignment(self):
        move = change("moved", previous_position=[1, 0, 0], after_position=[2, 0, 0])
        (event,) = pair_events([move], SHIFT)
        self.assertEqual((event["kind"], event["previous_position"], event["position"]), ("moved", [1, 0, 0], [12, 0, 0]))

    def test_reverse_swaps_the_ends_and_keeps_each_in_the_new_before_frame(self):
        # Reversed run: its before scan is the old after scan; its alignment maps old-before coordinates over.
        move = change("moved", previous_position=[1, 0, 0], after_position=[2, 0, 0])
        (event,) = pair_events([move], SHIFT, reverse=True)
        self.assertEqual((event["previous_position"], event["position"]), ([2, 0, 0], [11, 0, 0]))
        (gone,) = pair_events([change("missing", position=[1, 0, 0])], SHIFT, reverse=True)
        self.assertEqual((gone["kind"], gone["position"]), ("new", [11, 0, 0]))
        (added,) = pair_events([change("new", after_position=[2, 0, 0])], SHIFT, reverse=True)
        self.assertEqual((added["kind"], added["position"]), ("missing", [2, 0, 0]))

    def test_position_in_before_coordinates_as_real_pairs_defines_it(self):
        (event,) = pair_events([change("new", position=[3, 0, 0])], SHIFT)
        self.assertEqual(event["position"], [3, 0, 0])
        (event,) = pair_events([change("new", position=[3, 0, 0])], SHIFT, reverse=True)
        self.assertEqual((event["kind"], event["position"]), ("missing", [13, 0, 0]))

    def test_a_change_without_a_place_makes_the_pair_unlabelled(self):
        self.assertIsNone(pair_events([change("moved", previous_position=[1, 0, 0])], SHIFT))
        self.assertEqual(pair_events([change("rotated")], SHIFT), [])

    def test_reverse_scales_the_box_and_the_unit_with_the_runs_alignment(self):
        double = np.diag([2.0, 2.0, 2.0, 1.0])  # one unit of the first scan is two of the second
        (event,) = pair_events([change("missing", position=[1, 0, 0], size=[1, 1, 1])], double, reverse=True)
        np.testing.assert_allclose(event["position"], [2, 0, 0])
        np.testing.assert_allclose(event["size"], [2, 2, 2])
        run = {"metric": False, "after_to_before": double.tolist()}
        self.assertEqual(unit_metres({}, run, 0.5, reverse=False), 0.5)
        self.assertAlmostEqual(unit_metres({}, run, 0.5, reverse=True), 0.25)
        self.assertIsNone(unit_metres({"before": Path("no-such-scan")}, run, None, reverse=False))


class RunPairTests(unittest.TestCase):
    def test_a_move_from_a_faded_place_is_scored_on_scan_directories(self):
        from changes.tests.scenes import scenes

        before, after, _ = scenes()["moved chair, ghost"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, model in (("b", before), ("a", after)):
                (root / name).mkdir()
                (root / name / "room_model.json").write_text(model.model_dump_json())
                (root / name / "model_info.json").write_text("{}")  # an AR scan: metres
            truth = [change("moved", previous_position=[1.5, 0.45, 1.5], after_position=[2.8, 0.45, 2.2],
                            size=[0.5, 0.9, 0.5])]
            pair = {"id": "golden", "room": "golden", "before": "b", "after": "a", "unchanged": False, "changes": truth}
            camera = {"name": "frame_00000.jpg", "position": [3, 1.5, -2], "rotation": np.eye(3).tolist(),
                      "width": 64, "height": 64, "focal": [40, 40], "principal_point": [32, 32]}
            for name in ("b", "a"):
                (root / name / "cameras.json").write_text(json.dumps({"cameras": [camera]}))
            entry = run_pair(pair, root, [VARIANTS["baseline"], VARIANTS["endpoints"]], 0.3, debugger=root / "debug")
            self.assertIsNone(phone_depth(root / "b", "frame_00000.jpg"))
            report = json.loads((root / "debug" / "golden" / "results.json").read_text())
        self.assertTrue(entry["metric"])
        self.assertEqual(entry["truth"], "positions")
        result = entry["variants"]["baseline"]
        self.assertEqual((result["detection"]["hits"], result["detection"]["false_alarms"]), (2, 0))
        self.assertEqual(result["association"]["correct"], 1)
        self.assertGreater(result["ends"][0]["points"], 0)  # the faded place's own points
        json.dumps(entry)
        # What frontend/src/pages/AlignmentDebug.jsx requires of a report it loads.
        room = report["rooms"]["golden"]
        self.assertTrue(room["capture"]["before"] and room["capture"]["after"] and room["capture"]["after_to_before"])
        self.assertIsInstance(room["events"], list)
        self.assertIn("after_to_world", room["runs"]["shipped"])
        for run in room["runs"].values():
            self.assertTrue(all(isinstance(run.get(key), list) for key in ("after_to_world", "missed")))
        shown = room["runs"]["100"]
        self.assertEqual(len(shown["predictions"]), 1)
        self.assertEqual(set(shown["evidence"]["sources"][0]["endpoint_verification"]), {"missing", "new"})
        self.assertEqual(shown["endpoint_summary"]["variant"], "endpoints")


if __name__ == "__main__":
    unittest.main()
