import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import prepare, store, worker
from main import app
from models import ReconstructionResult
from reconstruction import Scan


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The API on temporary directories, with background jobs run right away."""
    monkeypatch.setenv("SCANS_DIR", str(tmp_path / "scans"))
    monkeypatch.setenv("COMPARISONS_DIR", str(tmp_path / "comparisons"))
    monkeypatch.setattr(worker, "submit", lambda job, *args: job(*args))
    monkeypatch.setattr(worker, "_active", set())  # no job of an earlier test still counts as queued
    monkeypatch.setattr(prepare, "submit", lambda job, *args: None)  # no COLMAP on the test frames; test_prepare.py runs it
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)  # the admin routes are off unless a test sets one
    with TestClient(app) as client:
        yield client


ADMIN_TOKEN = "test-admin-token"


@pytest.fixture
def admin(monkeypatch) -> dict:
    """The server has an admin token; these headers carry it (api/admin.py)."""
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
def jpeg() -> bytes:
    """A 640x480 frame; reconstruction needs at least 480p."""
    image = np.random.default_rng(0).integers(0, 255, (480, 640, 3), dtype=np.uint8)
    ok, data = cv2.imencode(".jpg", image)
    assert ok
    return data.tobytes()


def fake_process(status="ok", error=None):
    """Stands in for COLMAP, which takes minutes."""
    return lambda scan_dir, on_progress=None: ReconstructionResult(status=status, error=error, num_frames=25, num_registered=24, num_points=100)


def ok_scan(points) -> str:
    """A scan on disk that reconstruction finished, holding the given XYZ array."""
    from changes.tests.room import model

    scan_id = store.create_scan()
    path = store.scan_path(scan_id)
    Scan(path).room_model_path.write_text(model(points).model_dump_json())
    store.save_scan_state(scan_id, store.ScanState(status="ok"))
    return scan_id
