"""/api/twin on synthetic scans (twin/tests/synthetic.py), geometry only (no detector download)."""

import struct

import pytest

from api import store
from twin.tests.synthetic import Room, Thing, write_scan


@pytest.fixture(autouse=True)
def no_detector(monkeypatch):
    monkeypatch.setenv("TWIN_PERCEPTION", "none")


def synthetic_scan(room: Room, seed: int) -> str:
    scan_id = store.create_scan()
    write_scan(store.scan_path(scan_id), room, seed=seed)
    store.save_scan_state(scan_id, store.ScanState(status="ok"))
    return scan_id


def test_comparison_finds_the_removed_box_and_serves_scene_and_points(client):
    box = Thing("box", "object", (2.0, 1.2), (0.6, 0.8, 0.6))
    shelf = Thing("shelf", "object", (-2.3, -1.8), (0.8, 1.8, 0.4))
    desk = Thing("desk", "object", (0.8, -1.9), (1.4, 0.75, 0.7))  # the room must not look the same turned round
    before = synthetic_scan(Room(things=[box, shelf, desk]), 1)
    after = synthetic_scan(Room(things=[shelf, desk]), 2)

    response = client.post("/api/twin/comparisons", json={"before": before, "after": after})
    assert response.status_code == 202 and response.json()["status"] == "processing"
    body = client.get(f"/api/twin/comparisons/{response.json()['id']}").json()
    assert body["status"] == "ok" and body["schema"] == "lantern.twin.comparison/1"
    assert body["registration"]["status"] == "ok"
    statuses = sorted(c["status"] for c in body["changes"])
    assert statuses == ["removed", "unchanged", "unchanged"]

    scene = client.get(f"/api/twin/scans/{before}/scene").json()
    assert len(scene["objects"]) == 3 and scene["perception"] == "none"
    raw = client.get(f"/api/twin/scans/{before}/points").content
    (n,) = struct.unpack_from("<I", raw)
    assert len(raw) == 4 + n * (12 + 3 + 2)


def test_rejects_unprocessed_and_unknown_scans(client):
    scan_id = store.create_scan()
    assert client.post("/api/twin/comparisons", json={"before": scan_id, "after": "nope"}).json()["detail"]["code"] == "scan_not_ready"
    assert client.get("/api/twin/scans/nope/scene").json()["detail"]["code"] == "scan_not_found"
    assert client.get("/api/twin/comparisons/nope").status_code == 404
    assert client.get("/api/twin/comparisons").status_code == 405  # no list of every comparison


def test_a_comparison_cut_off_by_a_restart_is_failed_not_processing_forever(client):
    from api import twin
    from twin.schema import Comparison

    twin._save(Comparison(id="cut", before="a", after="b", status="processing"))  # as left by a restarted server
    stored = twin._comparison_file("cut").read_text()
    body = client.get("/api/twin/comparisons/cut").json()
    assert body["status"] == "failed" and body["error"]["code"] == "interrupted"
    assert twin._comparison_file("cut").read_text() == stored  # a GET writes nothing
