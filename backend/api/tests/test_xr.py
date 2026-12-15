"""The XR scan routes (api/xr.py). Reconstruction itself is faked here; it is tested in
reconstruction/tests/test_xr.py."""

import json

import numpy as np

from api import worker, xr
from models import ReconstructionResult
from reconstruction import Scan
from reconstruction.xr import XrScan
from api import store

META = {"pose": np.eye(4).ravel().tolist(), "intrinsics": {"fx": 500, "fy": 500, "cx": 320, "cy": 240}, "time": 12.5}


def code(response) -> str:
    return response.json()["detail"]["code"]


def upload(client, scan_id, jpeg, meta=META, depth=None):
    files = {"file": ("f.jpg", jpeg)}
    if depth is not None:
        files["depth"] = ("depth.bin", depth)
    return client.post(f"/api/xr/scans/{scan_id}/frames", files=files, data={"meta": json.dumps(meta)})


def test_frames_are_stored_with_pose_and_depth_and_count_as_normal_frames(client, jpeg, tmp_path):
    scan_id = client.post("/api/xr/scans").json()["id"]
    depth = np.full((90, 160), 2000, "<u2").tobytes()
    response = upload(client, scan_id, jpeg, {**META, "depth_size": [160, 90]}, depth)
    assert response.status_code == 201 and response.json() == {"name": "frame_00000.jpg", "num_frames": 1}
    assert client.get(f"/api/scans/{scan_id}").json()["num_frames"] == 1  # the ordinary status route
    xr_dir = tmp_path / "scans" / scan_id / "xr"
    assert json.loads((xr_dir / "frame_00000.json").read_text())["focal"] == [500, 500]
    assert (xr_dir / "frame_00000.depth.png").is_file()


def test_bad_xr_frames_are_rejected(client, jpeg):
    scan_id = client.post("/api/xr/scans").json()["id"]
    response = client.post(f"/api/xr/scans/{scan_id}/frames", files={"file": ("f.jpg", jpeg)}, data={"meta": "not json"})
    assert response.status_code == 422 and code(response) == "invalid_metadata"
    response = upload(client, scan_id, jpeg, {**META, "pose": [1, 2, 3]})
    assert response.status_code == 422 and code(response) == "invalid_metadata"
    assert client.get(f"/api/scans/{scan_id}").json()["num_frames"] == 0


def test_plain_scans_are_not_xr_scans(client, jpeg):
    scan_id = client.post("/api/scans").json()["id"]
    response = upload(client, scan_id, jpeg)
    assert response.status_code == 409 and code(response) == "not_an_xr_scan"


def test_session_report_process_and_info(client, jpeg, monkeypatch):
    scan_id = client.post("/api/xr/scans").json()["id"]
    upload(client, scan_id, jpeg)
    assert client.post(f"/api/xr/scans/{scan_id}/session", json={"kept": 1, "timings_ms": {"pose": {"mean": 0.1}}}).status_code == 204
    assert code(client.get(f"/api/xr/scans/{scan_id}/info")) == "scan_not_ready"

    calls = []

    def fake(scan_dir, on_progress=None):
        calls.append(scan_dir.name)
        (scan_dir / "model_info.json").write_text(json.dumps({
            "method": "combined", "origin": [0, 0, 0], "num_frames": 1, "num_registered": 1, "num_sparse_points": 10,
            "num_depth_points": 0, "extent": [5, 2.6, 4], "seconds": {"features": 1.0}, "phone": {"kept": 1},
        }))
        return ReconstructionResult(status="ok", num_frames=1, num_registered=1, num_points=10)

    monkeypatch.setattr(xr, "process_xr_scan", fake)
    response = client.post(f"/api/xr/scans/{scan_id}/process")
    assert response.status_code == 202
    assert calls == [scan_id]
    assert client.get(f"/api/scans/{scan_id}").json()["status"] == "ok"
    info = client.get(f"/api/xr/scans/{scan_id}/info").json()
    assert info["units"] == "metres" and info["extent"] == [5, 2.6, 4] and info["phone"] == {"kept": 1}


def test_room_map_is_stored_and_checked(client):
    scan_id = client.post("/api/xr/scans").json()["id"]
    room_map = {"version": 1, "cell": 0.1, "floor_y": -1.4, "cells": [[1, 2, -1.4, 0.3, 1]],
                "planes": [{"orientation": "vertical", "polygon": [[0, -1.4, 0], [1, -1.4, 0], [1, 1, 0]]}], "path": [[0, 0, 0]]}
    assert client.post(f"/api/xr/scans/{scan_id}/map", json=room_map).status_code == 204
    stored = XrScan(store.scan_path(scan_id)).room_map_path
    assert json.loads(stored.read_text())["planes"][0]["orientation"] == "vertical"
    bad = client.post(f"/api/xr/scans/{scan_id}/map", json={**room_map, "planes": [{"orientation": "sideways", "polygon": []}]})
    assert bad.status_code == 422 and code(bad) == "invalid_room_map"
