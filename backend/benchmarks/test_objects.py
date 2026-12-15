import json
from types import SimpleNamespace

import numpy as np
import pytest

from benchmarks.objects import (
    TRUTH_DIR, box_corners, combine, count_score, demo_truth, load_count_truth, load_vocabulary, match,
    scene_predictions, score_scan, target_label,
)

VOCABULARY = load_vocabulary()


def truth(id, cls, lo, hi):
    return {"id": id, "class": cls, "lo": list(lo), "hi": list(hi)}


def prediction(id, label, lo, hi, confidence=0.5, score=None):
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    return {"id": id, "label": label, "confidence": confidence, "label_score": confidence if score is None else score,
            "lo": lo.tolist(), "hi": hi.tolist(), "centre": ((lo + hi) / 2).tolist()}


CHAIR = truth("c1", "chair", (0, 0, 0), (0.5, 1, 0.5))
TABLE = truth("t1", "table", (2, 0, 0), (3.6, 0.75, 0.8))


def test_match_is_one_to_one_and_prefers_more_pairs_over_overlap():
    # p0 overlaps both a little; p1 only the chair, but better. Two pairs beat one better pair.
    big = prediction("p0", "object", (0, 0, 0), (3.6, 1, 0.8))
    chair = prediction("p1", "chair", (0.02, 0, 0), (0.5, 1, 0.5))
    pairs = match([CHAIR, TABLE], [big, chair], margin=0.2, min_iou=0.1)
    assert sorted((i, j) for i, j, _ in pairs) == [(0, 1), (1, 0)]


def test_match_needs_overlap_or_centre_near_the_box():
    near = prediction("near", "chair", (0.55, 0, 0), (0.75, 1, 0.3))  # centre 15 cm outside, no overlap
    far = prediction("far", "chair", (1.0, 0, 0), (1.4, 1, 0.4))
    assert [(i, j) for i, j, _ in match([CHAIR], [far], margin=0.2)] == []
    assert [(i, j) for i, j, _ in match([CHAIR], [near], margin=0.2)] == [(0, 0)]
    assert match([CHAIR], [near], margin=0.1) == []
    assert match([], [near]) == [] and match([CHAIR], []) == []


def test_score_counts_names_misses_merges_and_extras():
    items = [dict(CHAIR), dict(TABLE), truth("c2", "chair", (5, 0, 5), (5.5, 1, 5.5)),
             truth("s1", "shelf", (8, 0, 0), (8.4, 2, 1)), truth("c3", "chair", (8.05, 0, 0.1), (8.3, 0.9, 0.4))]
    predictions = [
        prediction("p0", "chair", (0, 0, 0), (0.5, 1, 0.5), 0.8),         # chair, named right
        prediction("p1", "bench", (2, 0, 0), (3.6, 0.8, 0.8), 0.4),       # table, named wrong
        prediction("p2", "object", (7.9, 0, -0.1), (8.5, 2, 1.1), 0.6),   # shelf, unnamed; holds chair c3
        prediction("p3", "chair", (2.5, 0, 0.3), (2.7, 0.8, 0.5), 0.3),   # a piece of the table: fragment
        prediction("p4", "monitor", (20, 1, 20), (21, 2, 21), 0.2),       # nothing there
    ]
    items_copy = [dict(t) for t in items]
    m = score_scan(items_copy, predictions, match(items_copy, predictions))
    assert {k: m[k] for k in ("truth", "found", "correct", "wrong", "unnamed", "missed", "merged")} == \
        {"truth": 5, "found": 3, "correct": 1, "wrong": 1, "unnamed": 1, "missed": 2, "merged": 1}
    assert {k: m[k] for k in ("predictions", "named", "extra", "extra_fragment", "extra_no_truth", "extra_named")} == \
        {"predictions": 5, "named": 4, "extra": 2, "extra_fragment": 1, "extra_no_truth": 1, "extra_named": 2}
    assert m["confusion"] == {"chair": {"chair": 1, "(missed)": 2}, "table": {"bench": 1}, "shelf": {"object": 1}}
    assert items_copy[4]["merged_into"] == "p2" and items_copy[2]["merged_into"] is None
    assert predictions[3]["outcome"] == "extra_fragment" and predictions[4]["outcome"] == "extra_no_truth"


def test_combine_sums_scans_and_summarises_confidence():
    a = score_scan([dict(CHAIR)], [prediction("p0", "chair", (0, 0, 0), (0.5, 1, 0.5), 0.8)], [(0, 0, 1.0)])
    b = score_scan([dict(TABLE)], [prediction("p0", "bed", (2, 0, 0), (3.6, 0.75, 0.8), 0.2)], [(0, 0, 1.0)])
    total = combine([a, b])
    assert (total["truth"], total["correct"], total["wrong"], total["named"]) == (2, 1, 1, 2)
    assert total["name_precision"] == 0.5 and total["name_recall"] == 0.5 and total["found_rate"] == 1.0
    assert total["confidence_by_outcome"]["correct"] == {"n": 1, "confidence": 0.8, "label_score": 0.8}
    assert total["confidence_by_outcome"]["wrong"]["confidence"] == 0.2
    at_half = next(r for r in total["label_score_thresholds"] if r["min_label_score"] == 0.5)
    assert at_half == {"min_label_score": 0.5, "named": 1, "correct": 1, "precision": 1.0, "kept_correct": 1.0}


def test_box_corners_follow_the_twin_yaw():
    # Twin yaw turns x towards -z (twin.geometry.yaw_rotation): width 2 at 90° lies along -z/+z.
    corners = box_corners((0, 0, 0), np.pi / 2, (2.0, 1.0, 0.5))
    assert np.allclose(corners.min(0), [-0.25, -0.5, -1.0]) and np.allclose(corners.max(0), [0.25, 0.5, 1.0])
    from twin.geometry import yaw_rotation
    width_axis = yaw_rotation(0.3) @ [1.0, 0.0, 0.0]
    corners = box_corners((0, 0, 0), 0.3, (2.0, 0.0, 0.0))
    assert np.allclose(np.abs(corners @ width_axis), 1.0)


def test_scene_objects_are_moved_into_room_metres():
    rotation = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], float)  # 90° about +y
    fit = {"scale": 0.5, "rotation": rotation.tolist(), "translation": [1, 0, 2]}
    obj = SimpleNamespace(id="o0", category="object", label="couch_unknown", confidence=0.7, label_scores={"couch_unknown": 0.6},
                          centre=(2.0, 1.0, 0.0), yaw=0.0, size=(4.0, 2.0, 2.0))
    wall = SimpleNamespace(**{**vars(obj), "id": "o1", "category": "structure"})
    [p] = scene_predictions(SimpleNamespace(objects=[obj, wall]), fit, VOCABULARY)
    assert np.allclose(p["centre"], [1, 0.5, 1])
    assert np.allclose(p["lo"], [0.5, 0, 0]) and np.allclose(p["hi"], [1.5, 1, 2])
    assert p["label"] == "couch_unknown" and p["label_score"] == 0.6


def test_vocabulary_maps_twin_labels_and_keeps_the_rest():
    assert target_label("chair", VOCABULARY) == "chair"
    assert target_label("object", VOCABULARY) == "object"
    assert target_label("book", VOCABULARY) == "book"


def test_demo_truth_has_every_piece_of_furniture():
    rooms = demo_truth(VOCABULARY)
    counts = {key: (len(r["before"]), len(r["after"])) for key, r in rooms.items() if key in
              ("seminar-room", "lecture-hall", "student-lounge", "event-tent")}
    assert counts == {"seminar-room": (10, 11), "lecture-hall": (12, 12), "student-lounge": (7, 7), "event-tent": (9, 8)}
    tent = {i["id"]: i for i in rooms["event-tent"]["before"]}
    assert tent["crate-520+521"]["hi"][1] == pytest.approx(0.9)  # the stack is one item, the crate beside it another
    assert "crate-522" in tent
    assert all(i["class"] in VOCABULARY["classes"] for r in rooms.values() for i in r["before"] + r["after"])
    assert len(rooms["seminar-room"]["walk"]) == 270  # two laps of 120 frames and a 30-frame turn


def test_count_score_and_truth_files(tmp_path):
    result = count_score({"chair": 4, "desk": 2, "whiteboard": 1}, ["chair"] * 5 + ["bench", "object", "object", "book"], VOCABULARY)
    assert result["classes"]["chair"] == {"truth": 4, "predicted": 5, "hits": 4}
    assert result["classes"]["bench"] == {"truth": 0, "predicted": 1, "hits": 0}
    assert (result["truth"], result["predicted"], result["hits"]) == (7, 6, 4)
    assert result["count_recall"] == round(4 / 7, 3) and result["count_precision"] == round(4 / 6, 3)
    assert result["unnamed"] == 2 and result["other_labels"] == {"book": 1}
    load_count_truth(TRUTH_DIR / "example.json", VOCABULARY)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"scan": "x", "objects": {"armoire": 1}}))
    with pytest.raises(ValueError, match="armoire"):
        load_count_truth(bad, VOCABULARY)
