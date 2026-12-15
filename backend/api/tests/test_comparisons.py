"""Comparisons with the real alignment and change detection on small synthetic clouds."""

import numpy as np

from api import store
from api.tests.conftest import ok_scan
from changes.tests.room import sample_room


def code(response) -> str:
    return response.json()["detail"]["code"]


def _object(seed):
    rng = np.random.default_rng(seed)
    side = rng.uniform([-0.36, -0.24, -0.18], [0.36, 0.24, -0.18], (75, 3))
    top = rng.uniform([-0.36, 0.24, -0.18], [0.36, 0.24, 0.18], (55, 3))
    points = np.vstack((side, top))
    return points - points.mean(axis=0)


def compare(client, before: str, after: str):
    return client.post("/api/comparisons", json={"before": before, "after": after})


def compare_again(client, before: str, after: str):
    """A new comparison of a pair compared before (the API would answer the one that is done)."""
    for done in store.list_comparisons(lambda c: c.before == before and c.after == after):
        store.delete_comparison(done.id)
    return compare(client, before, after)


def test_moved_object_is_found_and_the_transform_is_returned(client):
    room = sample_room(1)
    before = np.vstack((room, _object(10) + [1.4, 1.3, 1.6]))
    after = np.vstack((room, _object(10) + [3.0, 1.4, 2.8]))
    after_local = (after - [6, -2, 4]) / 2  # the second reconstruction has its own origin and scale

    response = compare(client, ok_scan(before), ok_scan(after_local))
    assert response.status_code == 202

    body = client.get(f"/api/comparisons/{response.json()['id']}").json()
    assert body["status"] == "ok" and body["error"] is None
    assert [c["kind"] for c in body["changes"]] == ["moved"]
    np.testing.assert_allclose(body["changes"][0]["previous_position"], [1.4, 1.3, 1.6], atol=0.15)
    np.testing.assert_allclose(body["changes"][0]["position"], [3.0, 1.4, 2.8], atol=0.15)
    assert abs(body["after_to_before"]["scale"] - 2) < 0.1


def test_no_changes_is_ok_with_an_empty_list(client):
    response = compare(client, ok_scan(sample_room(1)), ok_scan(sample_room(2)))
    body = client.get(f"/api/comparisons/{response.json()['id']}").json()
    assert body["status"] == "ok" and body["changes"] == []


def test_alignment_failure_is_a_failed_comparison_not_an_empty_one(client):
    tiny = np.random.default_rng(0).uniform(0, 1, (10, 3))
    response = compare(client, ok_scan(sample_room(1)), ok_scan(tiny))
    assert response.status_code == 202  # both scans are fine, so the comparison starts

    body = client.get(f"/api/comparisons/{response.json()['id']}").json()
    assert body["status"] == "failed" and body["changes"] is None and body["after_to_before"] is None
    assert body["error"]["code"] == "alignment_failed"


def test_scans_that_are_not_ok_are_rejected_up_front(client):
    ready = ok_scan(sample_room(1))
    collecting = client.post("/api/scans").json()["id"]

    response = compare(client, ready, collecting)
    assert response.status_code == 409 and code(response) == "scan_not_ready"
    assert "after" in response.json()["detail"]["message"]
    assert client.get("/api/comparisons", params={"scan": ready}).json() == []  # nothing was created

    assert compare(client, ready, "nope").status_code == 404
    assert code(compare(client, ready, ready)) == "same_scan"


def test_list_by_pair_or_by_scan_newest_first_and_unknown_id(client):
    a, b, c = ok_scan(sample_room(1)), ok_scan(sample_room(2)), ok_scan(sample_room(3))
    first = compare(client, a, b).json()["id"]
    second = compare(client, c, a).json()["id"]
    third = compare(client, b, c).json()["id"]
    listed = lambda **params: [item["id"] for item in client.get("/api/comparisons", params=params).json()]
    assert listed(before=a, after=b) == [first]
    assert listed(before=b, after=a) == []  # the pair, in its order
    assert listed(scan=a) == [second, first]  # as before or as after
    assert listed(scan=c) == [third, second]
    assert listed(scan="nope") == []
    assert code(client.get("/api/comparisons/nope")) == "comparison_not_found"


def test_the_list_needs_a_filter(client):
    a, b = ok_scan(sample_room(1)), ok_scan(sample_room(2))
    compare(client, a, b)
    for params in ({}, {"before": a}, {"after": b}, {"before": a, "after": b, "scan": a}, {"scan": a, "before": a}, {"scan": ""}):
        response = client.get("/api/comparisons", params=params)
        assert response.status_code == 400 and code(response) == "filter_required", params


def _scene(scan_id: str, label: str, centre, size) -> None:
    """A twin scene for the scan, as twin/pipeline.py caches it, with one named object."""
    from twin.pipeline import twin_dir
    from twin.schema import SceneObject, Scene, Structure, Units

    obj = SceneObject(id="o1", label=label, confidence=0.9, centre=tuple(centre), yaw=0.0, size=tuple(size),
                      observed_bounds=(tuple(np.subtract(centre, size)), tuple(np.add(centre, size))),
                      num_points=100, point_ids="o1", colour=(0.5, 0.5, 0.5))
    scene = Scene(scan_id=scan_id, pipeline="webxr", units=Units(kind="metres"), perception="test",
                  structure=Structure(floor=0.0, ceiling=None), objects=[obj])
    folder = twin_dir(store.scan_path(scan_id))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scene.json").write_text(scene.model_dump_json(by_alias=True))


def test_changes_are_named_by_size_or_by_the_twin(client):
    room = sample_room(1)
    before = np.vstack((room, _object(10) + [1.4, 1.3, 1.6]))
    after = np.vstack((room, _object(10) + [3.0, 1.4, 2.8]))
    first, second = ok_scan(before), ok_scan(after)

    body = client.get(f"/api/comparisons/{compare(client, first, second).json()['id']}").json()
    assert [(c["kind"], c["label"], c["uncertain"]) for c in body["changes"]] == [("moved", "Chair-sized object", False)]

    _scene(first, "chair", [1.4, 1.3, 1.6], [0.7, 0.5, 0.4])  # the twin named it in the before scan
    body = client.get(f"/api/comparisons/{compare_again(client, first, second).json()['id']}").json()
    assert [c["label"] for c in body["changes"]] == ["Chair"]


def test_ar_scans_are_compared_in_metres(client, monkeypatch):
    from api import worker

    seen = []
    real = worker.compare
    monkeypatch.setattr(worker, "compare", lambda *args, **kwargs: seen.append(kwargs["metric"]) or real(*args, **kwargs))
    first, second = ok_scan(sample_room(1)), ok_scan(sample_room(2))
    compare(client, first, second)
    (store.scan_path(first) / "model_info.json").write_text("{}")
    compare_again(client, first, second)  # only one of them is AR
    (store.scan_path(second) / "model_info.json").write_text("{}")
    compare_again(client, first, second)
    assert seen == [False, False, True]
