import numpy as np

from api import store, worker
from api.tests.conftest import fake_process
from models import ScanError
from reconstruction import Scan


def code(response) -> str:
    return response.json()["detail"]["code"]


def test_create_scan_makes_the_directory_the_live_service_looks_for(client, tmp_path):
    response = client.post("/api/scans")
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "collecting" and body["num_frames"] == 0
    assert (tmp_path / "scans" / body["id"]).is_dir()


def test_unknown_or_malformed_ids_are_404(client):
    for scan_id in ("nope", "a.b", "x" * 80):
        assert client.get(f"/api/scans/{scan_id}").status_code == 404
    assert code(client.get("/api/scans/nope")) == "scan_not_found"


def test_add_frames(client, jpeg):
    scan_id = client.post("/api/scans").json()["id"]
    for i in range(2):
        response = client.post(f"/api/scans/{scan_id}/frames", files={"file": ("f.jpg", jpeg)}, data={"heading": "87.5", "tilt": "-3"})
        assert response.status_code == 201
        assert response.json() == {"name": f"frame_{i:05d}.jpg", "num_frames": i + 1}
    assert client.get(f"/api/scans/{scan_id}").json()["num_frames"] == 2


def test_bad_frames_are_rejected_with_the_scan_error(client, jpeg):
    scan_id = client.post("/api/scans").json()["id"]
    url = f"/api/scans/{scan_id}/frames"

    response = client.post(url, files={"file": ("f.jpg", b"not an image")})
    assert response.status_code == 422 and code(response) == "unreadable_frame"
    assert {"code", "message", "hint"} <= response.json()["detail"].keys()

    response = client.post(url, files={"file": ("f.jpg", jpeg)}, data={"heading": "nan"})
    assert response.status_code == 422 and code(response) == "invalid_metadata"

    assert client.get(f"/api/scans/{scan_id}").json()["num_frames"] == 0  # the scan keeps collecting


def test_oversized_frame_is_413(client, monkeypatch):
    from api import scans

    monkeypatch.setattr(scans, "MAX_FRAME_BYTES", 10)
    scan_id = client.post("/api/scans").json()["id"]
    response = client.post(f"/api/scans/{scan_id}/frames", files={"file": ("f.jpg", b"x" * 11)})
    assert response.status_code == 413 and code(response) == "frame_too_large"


def test_process_ok_then_model_and_no_more_frames(client, jpeg, monkeypatch):
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    scan_id = client.post("/api/scans").json()["id"]
    scan_dir = store.scan_path(scan_id)

    response = client.post(f"/api/scans/{scan_id}/process")
    assert response.status_code == 202 and response.json()["status"] == "processing"

    body = client.get(f"/api/scans/{scan_id}").json()
    assert body["status"] == "ok" and body["num_registered"] == 24 and body["error"] is None

    assert code(client.get(f"/api/scans/{scan_id}/model")) == "scan_not_ready"  # the fake wrote no model file
    (scan_dir / "room_model.json").write_text('{"points": [[0, 0, 0]]}')
    assert client.get(f"/api/scans/{scan_id}/model").json() == {"points": [[0, 0, 0]]}

    assert code(client.post(f"/api/scans/{scan_id}/frames", files={"file": ("f.jpg", jpeg)})) == "scan_not_collecting"
    assert code(client.post(f"/api/scans/{scan_id}/process")) == "scan_not_processable"


def test_incomplete_scan_takes_more_frames_and_can_be_processed_again(client, jpeg, monkeypatch):
    error = ScanError(code="partial_coverage", message="Only some frames fit.", hint="Film the missing walls again.")
    monkeypatch.setattr(worker, "process_scan", fake_process("incomplete", error))
    scan_id = client.post("/api/scans").json()["id"]
    client.post(f"/api/scans/{scan_id}/process")

    body = client.get(f"/api/scans/{scan_id}").json()
    assert body["status"] == "incomplete" and body["error"]["code"] == "partial_coverage"
    assert client.get(f"/api/scans/{scan_id}/model").status_code == 409

    assert client.post(f"/api/scans/{scan_id}/frames", files={"file": ("f.jpg", jpeg)}).status_code == 201
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    client.post(f"/api/scans/{scan_id}/process")
    assert client.get(f"/api/scans/{scan_id}").json()["status"] == "ok"


def test_failed_scan_is_final_unless_it_was_our_bug(client, monkeypatch):
    for error_code, processable in (("no_reconstruction", False), ("internal_error", True)):
        error = ScanError(code=error_code, message="m", hint="h")
        monkeypatch.setattr(worker, "process_scan", fake_process("failed", error))
        scan_id = client.post("/api/scans").json()["id"]
        client.post(f"/api/scans/{scan_id}/process")
        assert client.get(f"/api/scans/{scan_id}").json()["status"] == "failed"
        assert (client.post(f"/api/scans/{scan_id}/process").status_code == 202) is processable


def test_delete(client, monkeypatch):
    scan_id = client.post("/api/scans").json()["id"]
    assert client.delete(f"/api/scans/{scan_id}").status_code == 204
    assert client.get(f"/api/scans/{scan_id}").status_code == 404

    monkeypatch.setattr(worker, "submit", lambda job, *args: None)  # the job never finishes
    scan_id = client.post("/api/scans").json()["id"]
    client.post(f"/api/scans/{scan_id}/process")
    assert code(client.delete(f"/api/scans/{scan_id}")) == "scan_processing"


def test_directory_without_status_file_counts_as_collecting(client, tmp_path):
    (tmp_path / "scans" / "from-cli").mkdir(parents=True)  # like `python -m reconstruction room.mp4 data/scans/from-cli`
    assert client.get("/api/scans/from-cli").json()["status"] == "collecting"


def test_jobs_interrupted_by_a_restart_are_marked_failed(client, tmp_path):
    scan_id = client.post("/api/scans").json()["id"]
    store.save_scan_state(scan_id, store.ScanState(status="processing"))
    store.save_comparison(store.create_comparison("a", "b"))

    store.fail_interrupted_jobs()

    scan = client.get(f"/api/scans/{scan_id}").json()
    assert scan["status"] == "failed" and scan["error"]["code"] == "internal_error"
    assert client.post(f"/api/scans/{scan_id}/process").status_code == 202  # "try again" works
    (comparison,) = client.get("/api/comparisons", params={"scan": "a"}).json()
    assert comparison["status"] == "failed" and comparison["changes"] is None


def test_progress_and_preview_while_processing(client, jpeg, monkeypatch):
    from models import PreviewInfo, ProcessingProgress, ReconstructionResult
    from reconstruction import Scan, decode_preview
    from reconstruction.preview import INFO_FILE, POINTS_FILE, Preview, encode_preview, preview_dir

    scan_id = client.post("/api/scans").json()["id"]
    assert client.get(f"/api/scans/{scan_id}").json()["preview"] is None
    assert code(client.get(f"/api/scans/{scan_id}/preview")) == "no_preview"
    seen = []

    def process(scan_dir, on_progress=None):
        directory = preview_dir(Scan(scan_dir))
        directory.mkdir()
        info = PreviewInfo(version=1, source="cameras", calibration_pass=1, num_frames=1, num_points=2)
        (directory / POINTS_FILE).write_bytes(encode_preview(Preview(1, np.zeros((2, 3)), np.zeros((2, 3), np.uint8), np.ones((1, 3)))))
        (directory / INFO_FILE).write_text(info.model_dump_json())
        on_progress(ProcessingProgress(stage="mapping", message="Refining the model", preview=info))
        seen.append(client.get(f"/api/scans/{scan_id}").json())  # what a poll sees meanwhile
        return ReconstructionResult(status="ok", num_frames=25, num_registered=24, num_points=2)

    monkeypatch.setattr(worker, "process_scan", process)
    client.post(f"/api/scans/{scan_id}/process")

    during = seen[0]
    assert during["status"] == "processing"
    assert during["progress"]["stage"] == "mapping" and during["progress"]["preview"]["version"] == 1
    assert during["preview"]["source"] == "cameras"

    after = client.get(f"/api/scans/{scan_id}").json()
    assert after["status"] == "ok" and after["progress"] is None
    assert after["preview"]["version"] == 1  # kept after processing
    response = client.get(f"/api/scans/{scan_id}/preview")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    preview = decode_preview(response.content)
    assert preview.version == 1 and preview.points.shape == (2, 3)


def test_cameras_and_photos_of_a_finished_scan(client, jpeg, monkeypatch):
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    scan_id = client.post("/api/scans").json()["id"]
    scan = Scan(store.scan_path(scan_id))
    assert code(client.get(f"/api/scans/{scan_id}/cameras")) == "scan_not_ready"  # still collecting

    client.post(f"/api/scans/{scan_id}/process")
    assert code(client.get(f"/api/scans/{scan_id}/cameras")) == "no_cameras"  # processed before photos existed
    scan.cameras_path.write_text('{"cameras": [{"name": "frame_00000.jpg"}]}')
    scan.photos_dir.mkdir()
    (scan.photos_dir / "frame_00000.jpg").write_bytes(jpeg)

    assert client.get(f"/api/scans/{scan_id}/cameras").json() == {"cameras": [{"name": "frame_00000.jpg"}]}
    response = client.get(f"/api/scans/{scan_id}/frames/frame_00000.jpg")
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg" and response.content == jpeg
    assert code(client.get(f"/api/scans/{scan_id}/frames/frame_00001.jpg")) == "frame_not_found"


def test_photo_names_cannot_leave_the_photos_directory(client):
    scan_id = client.post("/api/scans").json()["id"]
    scan = Scan(store.scan_path(scan_id))
    (scan.root / "secret.jpg").write_bytes(b"x")
    scan.photos_dir.mkdir()
    for name in ("..%2Fsecret.jpg", "%2E%2E%2Fsecret.jpg", "status.json", ".jpg"):
        assert client.get(f"/api/scans/{scan_id}/frames/{name}").status_code == 404


def test_folders_that_are_not_scans_are_ignored(client, admin):
    """A half-unpacked bundle (`.<id>.<hex>.tmp`) or other stray folder must not break the list
    or the restart recovery."""
    scan_id = client.post("/api/scans").json()["id"]
    (store.config.scans_dir() / f".{scan_id}.0123abcd.tmp").mkdir()
    (store.config.scans_dir() / "not a scan").mkdir()
    response = client.get("/api/scans", headers=admin)
    assert response.status_code == 200
    assert [scan["id"] for scan in response.json()] == [scan_id]
    store.fail_interrupted_jobs()  # used to raise NotFound on the stray folders
