"""Ids (api/config.py `new_id`): 64 hex characters from the CSPRNG for everything made from 9 Dec
2026 on, while scans and comparisons from before, with 32 (uuid4), keep working."""

import re
import uuid

from api import config, store
from api.tests.conftest import ok_scan
from api.tests.test_bundle import scan_with_files, upload
from changes.tests.room import sample_room

NEW_ID = re.compile(r"[0-9a-f]{64}")


def test_new_ids_are_64_lowercase_hex_characters_and_never_repeat():
    ids = [config.new_id() for _ in range(10_000)]
    assert all(NEW_ID.fullmatch(scan_id) for scan_id in ids)
    assert len(set(ids)) == len(ids)
    assert all(config.ID_PATTERN.fullmatch(scan_id) for scan_id in ids)  # still a valid id everywhere


def test_every_id_the_server_hands_out_is_new(client, tmp_path):
    a, b = ok_scan(sample_room(1)), ok_scan(sample_room(2))
    assert NEW_ID.fullmatch(a) and NEW_ID.fullmatch(b)
    assert NEW_ID.fullmatch(client.post("/api/scans").json()["id"])
    assert NEW_ID.fullmatch(client.post("/api/xr/scans").json()["id"])
    assert NEW_ID.fullmatch(client.post("/api/comparisons", json={"before": a, "after": b}).json()["id"])
    assert NEW_ID.fullmatch(client.post("/api/scans/bundle/uploads", params={"size": 10}).json()["id"])
    scan_id = scan_with_files(client, tmp_path)
    imported = upload(client, client.get(f"/api/scans/{scan_id}/bundle").content).json()
    assert NEW_ID.fullmatch(imported["id"]) and imported["source_id"] == scan_id


def test_scans_and_comparisons_with_old_32_character_ids_still_work(client, tmp_path, monkeypatch):
    old_before, old_after, old_comparison, old_files = (uuid.uuid4().hex for _ in range(4))
    old = iter((old_before, old_after, old_comparison, old_files))
    with monkeypatch.context() as patch:
        patch.setattr(config, "new_id", lambda: next(old))  # as the server made them before 9 Dec 2026
        before, after = ok_scan(sample_room(1)), ok_scan(sample_room(2))
        comparison = client.post("/api/comparisons", json={"before": before, "after": after}).json()
        files = scan_with_files(client, tmp_path)
    assert (before, after, comparison["id"], files) == (old_before, old_after, old_comparison, old_files)
    assert (tmp_path / "scans" / old_before).is_dir() and len(old_before) == 32

    assert client.get(f"/api/scans/{old_before}").json()["status"] == "ok"
    assert client.get(f"/api/scans/{old_before}/model").status_code == 200
    assert client.get(f"/api/comparisons/{old_comparison}").json()["status"] == "ok"
    assert [c["id"] for c in client.get("/api/comparisons", params={"scan": old_after}).json()] == [old_comparison]

    # A new scan compares with an old one, and an old scan's zip comes back in under a new id.
    newer = ok_scan(sample_room(3))
    mixed = client.post("/api/comparisons", json={"before": old_before, "after": newer}).json()
    assert NEW_ID.fullmatch(mixed["id"]) and client.get(f"/api/comparisons/{mixed['id']}").json()["status"] == "ok"
    imported = upload(client, client.get(f"/api/scans/{old_files}/bundle").content).json()
    assert NEW_ID.fullmatch(imported["id"]) and imported["source_id"] == old_files
    assert sorted(store.list_scans()) == sorted([old_before, old_after, old_files, newer, imported["id"]])
