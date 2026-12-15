"""The job queue (api/worker.py): a crash ends a job `failed`, never `processing` forever; jobs
are tracked, kept from running twice and capped."""

import pytest

from api import store, twin, worker
from api.tests.conftest import fake_process, ok_scan
from changes.tests.room import sample_room


def code(response) -> str:
    return response.json()["detail"]["code"]


@pytest.fixture
def held(monkeypatch) -> list:
    """Jobs are queued but never run (as behind a long job); the list holds them."""
    queued = []
    monkeypatch.setattr(worker, "submit", lambda job, *args: queued.append((job, args)))
    return queued


def crash(*args, **kwargs):
    raise RuntimeError("a bug")


def test_a_crash_in_processing_fails_the_scan(client, jpeg, monkeypatch):
    for broken in ("process_scan", "_report"):
        monkeypatch.setattr(worker, "process_scan", fake_process("ok") if broken != "process_scan" else crash)
        if broken == "_report":
            monkeypatch.setattr(worker, "process_scan", lambda scan_dir, on_progress: on_progress(None))
        scan_id = client.post("/api/scans").json()["id"]
        client.post(f"/api/scans/{scan_id}/frames", files={"file": ("f.jpg", jpeg, "image/jpeg")})
        assert client.post(f"/api/scans/{scan_id}/process").status_code == 202
        body = client.get(f"/api/scans/{scan_id}").json()
        assert body["status"] == "failed" and body["error"]["code"] == "internal_error", broken
        assert body["num_frames"] == 1
        assert not worker.is_active(worker.scan_key(scan_id))
    assert client.post(f"/api/scans/{scan_id}/process").status_code == 202  # internal_error: can be processed again


def test_a_crash_while_saving_still_fails_the_scan(client, monkeypatch):
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    real = store.save_scan_state

    def save(scan_id, state):
        if state.status == "ok":
            raise OSError("disk full")
        real(scan_id, state)

    monkeypatch.setattr(store, "save_scan_state", save)
    scan_id = client.post("/api/scans").json()["id"]
    client.post(f"/api/scans/{scan_id}/process")
    assert client.get(f"/api/scans/{scan_id}").json()["error"]["code"] == "internal_error"


def test_a_crash_of_the_ar_pipeline_fails_the_scan(client, monkeypatch):
    from api import xr

    monkeypatch.setattr(xr, "process_xr_scan", crash)
    scan_id = client.post("/api/xr/scans").json()["id"]
    assert client.post(f"/api/xr/scans/{scan_id}/process").status_code == 202
    assert client.get(f"/api/scans/{scan_id}").json()["error"]["code"] == "internal_error"


def test_a_crash_after_comparing_fails_the_comparison(client, monkeypatch):
    monkeypatch.setattr(worker, "_transform", crash)
    room = sample_room(1)
    response = client.post("/api/comparisons", json={"before": ok_scan(room), "after": ok_scan(room)})
    body = client.get(f"/api/comparisons/{response.json()['id']}").json()
    assert body["status"] == "failed" and body["error"]["code"] == "internal_error" and body["changes"] is None


def test_a_scan_left_processing_without_a_job_can_be_deleted(client, held):
    queued = client.post("/api/scans").json()["id"]
    client.post(f"/api/scans/{queued}/process")
    assert code(client.delete(f"/api/scans/{queued}")) == "scan_processing"  # its job is waiting

    orphan = client.post("/api/scans").json()["id"]
    store.save_scan_state(orphan, store.ScanState(status="processing"))  # its job is gone
    assert client.delete(f"/api/scans/{orphan}").status_code == 204


def test_the_same_pair_gets_the_comparison_under_way_or_done(client, held):
    before, after = ok_scan(sample_room(1)), ok_scan(sample_room(1))
    pair = {"before": before, "after": after}
    first = client.post("/api/comparisons", json=pair).json()["id"]
    assert client.post("/api/comparisons", json=pair).json()["id"] == first  # under way
    assert len(held) == 1
    assert client.post("/api/comparisons", json={"before": after, "after": before}).json()["id"] != first  # another pair

    job, args = held[0]
    job(*args)  # it runs and finishes
    assert client.get(f"/api/comparisons/{first}").json()["status"] == "ok"
    assert client.post("/api/comparisons", json=pair).json()["id"] == first  # done

    comparison = store.load_comparison(first)
    store.save_comparison(comparison.model_copy(update={"status": "failed"}))
    assert client.post("/api/comparisons", json=pair).json()["id"] != first  # failed: asked again


def test_a_twin_scene_is_queued_once(client, held, monkeypatch):
    monkeypatch.setattr(twin, "scene_is_current", lambda path, perception: False)
    monkeypatch.setattr(twin, "get_perception", lambda: None)
    scan_id = ok_scan(sample_room(1))
    for _ in range(3):
        assert client.post(f"/api/twin/scans/{scan_id}/scene").json() == {"status": "processing"}
    assert len(held) == 1


def test_a_full_queue_is_503_busy_and_changes_nothing(client, held, monkeypatch):
    monkeypatch.setattr(worker, "MAX_QUEUED", 1)
    first = client.post("/api/scans").json()["id"]
    assert client.post(f"/api/scans/{first}/process").status_code == 202

    second = client.post("/api/scans").json()["id"]
    response = client.post(f"/api/scans/{second}/process")
    assert (response.status_code, code(response)) == (503, "busy")
    assert client.get(f"/api/scans/{second}").json()["status"] == "collecting"  # can simply be sent again

    room = sample_room(1)
    before, after = ok_scan(room), ok_scan(room)
    response = client.post("/api/comparisons", json={"before": before, "after": after})
    assert (response.status_code, code(response)) == (503, "busy")
    assert client.get("/api/comparisons", params={"scan": before}).json() == []
    response = client.post("/api/twin/comparisons", json={"before": before, "after": after})
    assert (response.status_code, code(response)) == (503, "busy")
    assert not list((store.config.comparisons_dir() / "twin").glob("*.json"))

    job, args = held.pop()
    job(*args)  # the first one is done: there is room again
    assert client.post(f"/api/scans/{second}/process").status_code == 202


@pytest.mark.parametrize("route", ["scans", "video", "xr"])
def test_a_double_post_queues_one_job(client, held, monkeypatch, route):
    """Two process requests for one scan at the same moment: one job, the other request is refused."""
    import threading
    import time

    from fastapi import HTTPException

    from api import scans, xr

    if route == "xr":
        scan_id = client.post("/api/xr/scans").json()["id"]
    else:
        scan_id = client.post("/api/scans").json()["id"]
    if route == "video":
        client.put(f"/api/scans/{scan_id}/video", content=b"video")
    endpoint = {"scans": scans.process, "video": scans.process_video, "xr": xr.process}[route]

    real = store.load_scan_state

    def slow(scan_id):  # both requests read the status before either has written `processing`
        state = real(scan_id)
        time.sleep(0.2)
        return state

    monkeypatch.setattr(store, "load_scan_state", slow)
    answers = []

    def post():
        try:
            endpoint(scan_id)
            answers.append(202)
        except HTTPException as error:
            answers.append((error.status_code, error.detail["code"]))

    threads = [threading.Thread(target=post) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers, key=str) == [(409, "scan_not_processable"), 202]
    assert len(held) == 1
