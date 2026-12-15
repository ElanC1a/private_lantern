"""Scoring of real scan pairs on hand-made detector outputs (no detector runs)."""

import json
from pathlib import Path

import pytest

from benchmarks import real_pairs as rp

HERE = Path(__file__).resolve().parent


def truth(*changes):
    return rp.load_room({"room": "R", "scans": {"before": ["b1"], "after": ["a1"]}, "changes": list(changes)})["changes"]


def counts(changes, reports, **kw):
    kw = {"rotations": False, "labels": False, "to_metres": 1.0} | kw
    return rp.score_pair(changes, reports, mode="counts", **kw)


def positions(changes, reports, **kw):
    kw = {"rotations": False, "labels": False, "to_metres": 1.0} | kw
    return rp.score_pair(changes, reports, mode="positions", **kw)


def robin_move(start, end):
    return rp.changes_predictions([{"kind": "moved", "position": end, "previous_position": start}])[0]


# --- labels and truth files -------------------------------------------------------------------


def test_labels_use_the_twins_words():
    from twin.perception import LABELS

    assert rp.TWIN_LABELS == set(LABELS.values())
    assert rp.normalise_label("Backpack") == "bag"
    assert rp.normalise_label(" chairs ") == "chair"
    assert rp.normalise_label("desk") == "table"
    assert rp.normalise_label("bin") == "bin"
    assert rp.labels_agree("backpack", "bag")
    assert rp.labels_agree("bin", "object")  # unlabelled fits anything
    assert not rp.labels_agree("bin", "chair")


def test_example_loads_and_gives_an_unchanged_pair_and_two_changed_pairs():
    room = rp.load_room(json.loads((HERE / "real_truth/example.json").read_text()), "example.json")
    pairs = rp.room_pairs(room)
    assert [(p["before_name"], p["after_name"], p["unchanged"]) for p in pairs] == [
        ("before 1", "before 2", True), ("before 1", "after", False), ("before 2", "after", False)]
    assert pairs[0]["changes"] == [] and len(pairs[1]["changes"]) == 4
    assert not any(p["anchored"] for p in pairs)


def test_positions_only_anchor_pairs_of_the_first_before_scan_and_only_when_complete():
    move = {"kind": "moved", "label": "chair", "position": [1, 0, 0], "previous_position": [0, 0, 0]}
    room = rp.load_room({"room": "R", "scans": {"before": ["b1", "b2"], "after": ["a1"]}, "changes": [move]})
    assert [p["anchored"] for p in rp.room_pairs(room)] == [False, True, False]
    half = dict(move, previous_position=None)
    room = rp.load_room({"room": "R", "scans": {"before": ["b1"], "after": ["a1"]}, "changes": [half]})
    assert [p["anchored"] for p in rp.room_pairs(room)] == [False]


@pytest.mark.parametrize("bad", [
    {"room": "R", "scans": {"before": []}},
    {"room": "R", "scans": {"before": ["b"]}, "changes": [{"kind": "turned"}]},
    {"room": "R", "scans": {"before": ["b"]}, "changes": [{"kind": "moved", "distance_m": -1}]},
    {"room": "R", "scans": {"before": ["b"]}, "changes": [{"kind": "new", "position": [0, 0, 0], "previous_position": [1, 0, 0]}]},
    {"room": "R", "scans": {"before": ["b"]}, "changes": [{"kind": "new", "position": [0, 0]}]},
])
def test_bad_truth_is_refused(bad):
    with pytest.raises(rp.TruthError):
        rp.load_room(bad)


def test_directory_skips_the_template(tmp_path):
    (tmp_path / "example.json").write_text("{}")
    (tmp_path / "e21.json").write_text(json.dumps({"room": "E21", "scans": {"before": ["b"], "after": ["a"]}}))
    assert [r["room"] for r in rp.load_truth_dir(tmp_path)] == ["E21"]


# --- detector outputs ------------------------------------------------------------------------


def test_twin_statuses_map_onto_truth_kinds_and_abstentions_stay_apart():
    raw = [
        {"status": "moved", "label": "chair", "before_centre": [0, 0, 0], "after_centre": [1, 0, 0], "distance": 1.0, "distance_m": 1.2},
        {"status": "rotated", "label": "chair", "before_centre": [2, 0, 0], "after_centre": [2, 0, 0], "rotation_degrees": -88.0},
        {"status": "added", "label": "bag", "after_centre": [3, 0, 0]},
        {"status": "removed", "label": "object", "before_centre": [4, 0, 0]},
        {"status": "possibly_occluded", "label": "chair"}, {"status": "uncertain", "label": "object"},
        {"status": "not_observed", "label": "table"}, {"status": "unchanged", "label": "table"},
    ]
    reports, other = rp.twin_predictions(raw)
    assert [r["kind"] for r in reports] == ["moved", "rotated", "new", "missing"]
    assert reports[0]["previous_position"] == [0, 0, 0] and reports[0]["position"] == [1, 0, 0]
    assert reports[1]["degrees"] == 88.0
    assert reports[3]["position"] == [4, 0, 0]
    assert other == {"possibly_occluded": 1, "not_observed": 1, "uncertain": 1, "unchanged": 1}


# --- counts mode -----------------------------------------------------------------------------


def test_a_move_reported_as_missing_and_new_is_a_missed_move_and_two_false_alarms():
    changes = truth({"kind": "moved", "label": "chair", "distance_m": 1.5})
    reports = rp.changes_predictions([{"kind": "missing", "position": [0, 0, 0]}, {"kind": "new", "position": [1.5, 0, 0]}])
    s = counts(changes, reports)
    assert (s["hits"], s["missed"], s["false_alarms"]) == (0, 1, 2)


def test_a_move_counts_only_with_a_plausible_distance():
    changes = truth({"kind": "moved", "label": "chair", "distance_m": 1.5})
    assert counts(changes, [robin_move([0, 0, 0], [0.2, 0, 0])])["hits"] == 0  # jitter, not the chair
    assert counts(changes, [robin_move([0, 0, 0], [1.8, 0, 0])])["hits"] == 1
    # the before scan's units: 0.5 m each, so 3.6 units is 1.8 m
    assert counts(changes, [robin_move([0, 0, 0], [3.6, 0, 0])], to_metres=0.5)["hits"] == 1
    # without a scale the distance cannot be checked: kind only, and it says so
    s = counts(changes, [robin_move([0, 0, 0], [0.2, 0, 0])], to_metres=None)
    assert s["hits"] == 1 and any("distance not checked" in n for n in s["notes"])


def test_each_change_takes_one_report_and_the_closest_distance():
    changes = truth({"kind": "moved", "label": "chair", "distance_m": 1.4}, {"kind": "moved", "label": "chair", "distance_m": 2.4})
    reports = [robin_move([0, 0, 0], [2.3, 0, 0]), robin_move([0, 0, 0], [2.4, 0, 0]), robin_move([0, 0, 0], [1.4, 0, 0])]
    s = counts(changes, reports)
    assert (s["hits"], s["false_alarms"]) == (2, 1)
    assert {m["report"] for m in s["matches"]} == {1, 2}


def test_rotations_are_not_scorable_for_robins_detector_and_not_counted_missed():
    changes = truth({"kind": "rotated", "label": "chair", "degrees": 90}, {"kind": "missing", "label": "bin"})
    reports = rp.changes_predictions([{"kind": "missing", "position": [0, 0, 0]}, {"kind": "new", "position": [5, 0, 0]}])
    s = counts(changes, reports)
    assert (s["truth"], s["hits"], s["missed"], s["not_scorable"], s["false_alarms"]) == (1, 1, 0, 1, 1)
    assert any("no rotation output" in n for n in s["notes"])
    assert any("turned object" in n for n in s["notes"])


def test_twin_labels_and_angles_decide_its_hits():
    changes = truth({"kind": "missing", "label": "bin"}, {"kind": "new", "label": "backpack"},
                    {"kind": "rotated", "label": "chair", "degrees": 90})
    reports, _ = rp.twin_predictions([
        {"status": "removed", "label": "chair", "before_centre": [0, 0, 0]},  # not the bin
        {"status": "added", "label": "bag", "after_centre": [1, 0, 0]},
        {"status": "rotated", "label": "chair", "before_centre": [2, 0, 0], "rotation_degrees": 20},  # too little
    ])
    s = counts(changes, reports, rotations=True, labels=True)
    assert (s["hits"], s["missed"], s["false_alarms"]) == (1, 2, 2)
    assert s["per_kind"]["new"] == {"truth": 1, "reported": 1, "hits": 1}
    reports, _ = rp.twin_predictions([
        {"status": "removed", "label": "object", "before_centre": [0, 0, 0]},
        {"status": "rotated", "label": "chair", "before_centre": [2, 0, 0], "rotation_degrees": -95},
    ])
    s = counts(changes, reports, rotations=True, labels=True)
    assert (s["hits"], s["missed"], s["false_alarms"]) == (2, 1, 0)


def test_an_unchanged_pair_counts_only_false_alarms():
    reports, other = rp.twin_predictions([{"status": "added", "label": "object", "after_centre": [0, 0, 0]},
                                          {"status": "uncertain", "label": "chair"}])
    s = counts([], reports, rotations=True, labels=True)
    assert (s["truth"], s["hits"], s["missed"], s["false_alarms"]) == (0, 0, 0, 1)
    assert other["uncertain"] == 1


# --- positions mode --------------------------------------------------------------------------


def test_positions_need_both_ends_of_a_move_within_the_margin_in_metres():
    changes = truth({"kind": "moved", "label": "chair", "previous_position": [0, 0, 0], "position": [4, 0, 0]})
    near = robin_move([0.1, 0, 0], [4.1, 0, 0])
    wrong_start = robin_move([2, 0, 0], [4, 0, 0])
    assert positions(changes, [near])["hits"] == 1
    assert positions(changes, [wrong_start])["hits"] == 0
    # 0.1 units are 1 m when a unit is 10 m: outside the 0.3 m margin
    assert positions(changes, [near], to_metres=10.0)["hits"] == 0
    # a box widens the target
    boxed = truth({"kind": "moved", "label": "table", "previous_position": [0, 0, 0], "position": [4, 0, 0], "size": [2, 1, 1]})
    assert positions(boxed, [robin_move([1.2, 0, 0], [5.2, 0, 0])])["hits"] == 1


def test_positions_list_a_split_move_and_reports_at_a_rotated_object():
    changes = truth({"kind": "moved", "label": "chair", "previous_position": [0, 0, 0], "position": [4, 0, 0]},
                    {"kind": "rotated", "label": "chair", "position": [0, 0, 3]})
    reports = rp.changes_predictions([{"kind": "missing", "position": [0, 0, 0.1]}, {"kind": "new", "position": [4, 0, 0]},
                                      {"kind": "new", "position": [0.1, 0, 3]}, {"kind": "new", "position": [9, 0, 9]}])
    s = positions(changes, reports)
    assert (s["hits"], s["missed"], s["not_scorable"]) == (0, 1, 1)
    assert s["split_moves"] == [{"change": 0, "reports": [0, 1]}]
    assert (s["near_rotation"], s["false_alarms"]) == (1, 3)
    # the twin can say rotated: the same report near the turned chair is then a false alarm
    t = positions(changes, [dict(r, label="chair") for r in reports], rotations=True, labels=True)
    assert (t["near_rotation"], t["false_alarms"], t["missed"]) == (0, 4, 2)


def test_positions_without_a_scale_fall_back_to_counts():
    changes = truth({"kind": "new", "label": "box", "position": [0, 0, 0]})
    s = positions(changes, rp.changes_predictions([{"kind": "new", "position": [50, 0, 0]}]), to_metres=None)
    assert s["mode"] == "counts" and s["hits"] == 1


# --- inventory, summary and the command ------------------------------------------------------


def test_inventory_compares_noted_counts_with_found_objects():
    inv = rp.inventory({"chairs": 6, "desk": 2, "bin": 1}, ["chair", "chair", "table", "object", "object"])
    assert inv["labels"]["chairs"] == {"twin_label": "chair", "noted": 6, "found": 2}
    assert inv["labels"]["desk"]["found"] == 1
    assert inv["labels"]["bin"] == {"twin_label": None, "noted": 1, "found": None}
    assert inv["unlabelled_objects"] == 2


def test_command_scores_every_pair_with_stubbed_detectors(tmp_path, monkeypatch, capsys):
    scans = tmp_path / "scans"
    for scan in ("b1", "b2", "a1"):
        (scans / scan).mkdir(parents=True)
    (scans / "b1/model_info.json").write_text("{}")  # an AR scan: metres
    room = {"room": "E21", "scans": {"before": ["b1", "b2"], "after": ["a1"]},
            "changes": [{"kind": "moved", "label": "chair", "distance_m": 1.5}, {"kind": "rotated", "label": "chair", "degrees": 90}]}
    (tmp_path / "e21.json").write_text(json.dumps(room))

    def fake_changes(before, after):
        changes = [] if after.name == "b2" else [{"kind": "moved", "position": [1.5, 0, 0], "previous_position": [0, 0, 0]},
                                                  {"kind": "new", "position": [3, 0, 0]}]
        return {"raw": changes, "reports": rp.changes_predictions(changes)}

    def fake_twin(before, after, comparison_id):
        raw = [{"status": "uncertain", "label": "object"}]
        if after.name != "b2":
            raw.append({"status": "rotated", "label": "chair", "before_centre": [0, 0, 0], "rotation_degrees": 85})
        reports, other = rp.twin_predictions(raw)
        return {"raw": raw, "reports": reports, "abstained": {k: other[k] for k in rp.TWIN_ABSTAIN}, "before_labels": ["chair"]}

    monkeypatch.setattr(rp, "run_changes", fake_changes)
    monkeypatch.setattr(rp, "run_twin", fake_twin)
    rp.main(["--truth", str(tmp_path), "--scans-dir", str(scans), "--out", str(tmp_path / "out")])
    result = json.loads((tmp_path / "out/results.json").read_text())
    assert [p["id"] for p in result["pairs"]] == ["E21 · before 1 → before 2", "E21 · before 1 → after", "E21 · before 2 → after"]
    assert result["pairs"][1]["scale"]["source"] == "AR scan (metres)"
    assert result["summary"]["changes"] | {"seconds": 0} == {
        "pairs": 3, "errors": 0, "truth": 2, "hits": 2, "missed": 0, "false_alarms_changed": 2, "unchanged_pairs": 1,
        "false_alarms_unchanged": 0, "not_scorable": 2, "near_rotation": 0, "abstained": 0, "seconds": 0}
    twin = result["summary"]["twin"]
    assert (twin["truth"], twin["hits"], twin["false_alarms_changed"], twin["abstained"]) == (4, 2, 0, 3)
    out = capsys.readouterr().out
    assert "rot. n/a" in out and "E21 · before 1 → before 2" in out
