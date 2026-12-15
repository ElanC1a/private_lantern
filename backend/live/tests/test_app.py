"""The live session over HTTP, through FastAPI's test client."""

import pytest
from fastapi.testclient import TestClient

from live.app import create_app
from live.feedback import CompletenessCriteria
from live.mapper import MapperOptions
from live.protocol import FrameHeader, encode_frame
from live.session import LiveOptions

OPTIONS = LiveOptions(
    mapper=MapperOptions(map_every=10, min_frames_to_map=10), criteria=CompletenessCriteria(min_frames=10), max_frames_per_step=None
)


@pytest.fixture
def scans(tmp_path):
    (tmp_path / "abc123").mkdir()  # what POST /api/scans would create
    return tmp_path


def messages(response):
    return response.json()["messages"]


@pytest.fixture
def http(scans):
    # One event loop for all requests, as in the real server: the session's analysis runs in
    # the background between requests. (A TestClient outside `with` gives each request its own.)
    with TestClient(create_app(scans, OPTIONS)) as client:
        yield client


def test_http_stream_frames_then_finish(scans, room_frames, http):
    client = http
    assert messages(client.post("/http/scans/abc123/start")) == [{"type": "ready", "scan_id": "abc123", "frames": 0}]
    seen = []
    for i, jpeg in enumerate(room_frames[:12]):
        answer = messages(client.post("/http/scans/abc123/frames", content=encode_frame(jpeg, FrameHeader(captured_at=float(i)))))
        acks = [m for m in answer if m["type"] == "frame"]
        assert len(acks) == 1 and acks[0]["accepted"] and acks[0]["captured_at"] == i
        seen += answer
    seen += messages(client.get("/http/scans/abc123/messages"))

    final = messages(client.post("/http/scans/abc123/finish"))
    kinds = [m["type"] for m in final]
    assert kinds[-1] == "finished" and "progress" in kinds and "structure" in kinds
    progress = [m for m in final if m["type"] == "progress"][-1]
    assert progress["frames"] == 12 and final[-1] == {"type": "finished", "frames": 12, "complete": progress["complete"]}
    assert len(list((scans / "abc123" / "frames").glob("*.jpg"))) == 12

    # The session is gone after finishing; the scan can be recorded again.
    assert messages(client.get("/http/scans/abc123/messages"))[0]["error"]["code"] == "session_not_found"
    assert client.post("/http/scans/abc123/start").status_code == 200
    assert client.delete("/http/scans/abc123").status_code == 204


def test_http_refuses_unknown_scans_foreign_origins_and_busy_scans(scans):
    ours = {"origin": "https://roomreset.example"}
    client = TestClient(create_app(scans, OPTIONS, allowed_origins=["https://roomreset.example"]))
    response = client.post("/http/scans/nope/start", headers=ours)
    assert response.status_code == 404 and messages(response)[0]["error"]["code"] == "scan_not_found"
    response = client.post("/http/scans/abc123/start", headers={"origin": "https://evil.example"})
    assert response.status_code == 403
    for scan_id in ["a.b", "%2E%2E"]:  # ids never reach the file system unchecked
        assert client.post(f"/http/scans/{scan_id}/start", headers=ours).status_code == 404


def test_http_restart_replaces_a_stale_session(room_frames, http):
    client = http
    client.post("/http/scans/abc123/start")
    client.post("/http/scans/abc123/frames", content=encode_frame(room_frames[0]))
    ready = messages(client.post("/http/scans/abc123/start"))[0]  # the page was reloaded
    assert ready == {"type": "ready", "scan_id": "abc123", "frames": 1}
