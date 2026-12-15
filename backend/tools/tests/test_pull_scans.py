"""tools/pull_scans.py against a small fake backend on a local port, serving zips made by the API's
own `store.create_scan_bundle`."""

import email.utils
import io
import json
import threading
import zipfile
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import store
from tools import pull_scans


TOKEN = "admin-secret"


class FakeBackend:
    """`GET /api/scans`, `/api/scans/{id}/preview` (Last-Modified only) and `/api/scans/{id}/bundle`."""

    def __init__(self):
        self.scans: list[dict] = []
        self.bundles: dict[str, bytes] = {}
        self.dates: dict[str, datetime] = {}
        self.failures: dict[str, list[int]] = {}
        """Status codes the next bundle requests for an id answer with, before the zip."""
        self.list_body: bytes | None = None
        self.requests: list[str] = []
        self.token = TOKEN
        """The admin token `GET /api/scans` needs, as on the real server (api/admin.py)."""
        backend = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                backend.requests.append(self.path)
                parts = self.path.strip("/").split("/")
                if parts == ["api", "scans"]:
                    if self.headers.get("Authorization") != f"Bearer {backend.token}":
                        return self._send(404, b'{"detail": "Not Found"}', "application/json")
                    body = backend.list_body or json.dumps(backend.scans).encode()
                    return self._send(200, body, "application/json")
                if len(parts) == 4 and parts[:2] == ["api", "scans"]:
                    scan_id, what = parts[2], parts[3]
                    if what == "preview" and scan_id in backend.dates:
                        stamp = email.utils.format_datetime(backend.dates[scan_id], usegmt=True)
                        return self._send(206, b"L", "application/octet-stream", {"Last-Modified": stamp})
                    if what == "bundle" and scan_id in backend.bundles:
                        pending = backend.failures.get(scan_id)
                        if pending:
                            return self._send(pending.pop(0), b'{"detail": "boom"}', "application/json")
                        return self._send(200, backend.bundles[scan_id], "application/zip")
                self._send(404, b'{"detail": {"code": "scan_not_found", "message": "This scan does not exist.", "hint": ""}}', "application/json")

            def _send(self, code, body, kind, headers=None):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def add(self, scan_id: str, status: str, bundle: bytes, day: date | None = None) -> None:
        self.scans.append({"id": scan_id, "status": status, "num_frames": 1})
        self.bundles[scan_id] = bundle
        if day:
            self.dates[scan_id] = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)

    def bundle_requests(self) -> list[str]:
        return [path for path in self.requests if path.endswith("/bundle")]


@pytest.fixture
def backend():
    server = FakeBackend()
    yield server
    server.httpd.shutdown()
    server.httpd.server_close()


@pytest.fixture
def remote(tmp_path, monkeypatch) -> Path:
    """The server's scans folder; `bundle` zips a scan in it with the API's own code."""
    path = tmp_path / "remote"
    path.mkdir()
    monkeypatch.setenv("SCANS_DIR", str(path))
    return path


@pytest.fixture
def into(tmp_path) -> Path:
    return tmp_path / "local" / "scans"


def bundle(remote: Path, scan_id: str, status: str = "ok") -> bytes:
    """A scan on the "server" with a status file, one frame and a nested file, zipped by the API."""
    scan = remote / scan_id
    (scan / "frames").mkdir(parents=True)
    (scan / "frames" / "frame_000000.jpg").write_bytes(b"jpeg " + scan_id.encode())
    (scan / "sparse" / "0").mkdir(parents=True)
    (scan / "sparse" / "0" / "points3D.bin").write_bytes(bytes(range(256)) * 8)
    (scan / "status.json").write_text(store.ScanState(status=status).model_dump_json())
    return store.create_scan_bundle(scan_id)


def zip_of(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def pull(backend, into, **options) -> int:
    return pull_scans.run(backend.url, into, token=TOKEN, **options)


def test_extracts_into_the_same_id_and_records_where_it_came_from(backend, remote, into, monkeypatch):
    backend.add("aaa111", "ok", bundle(remote, "aaa111"), date(2026, 12, 5))

    assert pull(backend, into) == 0

    scan = into / "aaa111"
    assert (scan / "frames" / "frame_000000.jpg").read_bytes() == b"jpeg aaa111"
    assert (scan / "sparse" / "0" / "points3D.bin").read_bytes() == bytes(range(256)) * 8
    assert json.loads((scan / "status.json").read_text())["status"] == "ok"
    record = json.loads((into / "pulled.json").read_text())["aaa111"]
    assert record["server"] == backend.url
    assert record["status"] == "ok"
    assert datetime.fromisoformat(record["pulled_at"]).tzinfo is not None
    assert sorted(p.name for p in into.iterdir()) == ["aaa111", "pulled.json"]
    assert not pull_scans.staging_dir(into).exists()

    # And the local API opens it under the same id.
    monkeypatch.setenv("SCANS_DIR", str(into))
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    from main import app
    with TestClient(app) as client:
        answer = client.get("/api/scans/aaa111")
        assert answer.status_code == 200
        assert answer.json()["status"] == "ok"
        listed = client.get("/api/scans", headers={"Authorization": f"Bearer {TOKEN}"}).json()
        assert [s["id"] for s in listed] == ["aaa111"]


def test_skips_scans_already_here(backend, remote, into):
    backend.add("aaa111", "ok", bundle(remote, "aaa111"))
    backend.add("bbb222", "incomplete", bundle(remote, "bbb222", "incomplete"))
    here = into / "aaa111"
    here.mkdir(parents=True)
    (here / "status.json").write_text(json.dumps({"status": "ok"}))
    (here / "mine.txt").write_text("local work")

    assert pull(backend, into) == 0

    assert backend.bundle_requests() == ["/api/scans/bbb222/bundle"]
    assert (here / "mine.txt").read_text() == "local work"
    assert (into / "bbb222" / "status.json").is_file()
    assert list(json.loads((into / "pulled.json").read_text())) == ["bbb222"]

    # A second run downloads nothing.
    backend.requests.clear()
    assert pull(backend, into) == 0
    assert backend.bundle_requests() == []


def test_replaces_a_copy_without_a_status_file(backend, remote, into):
    backend.add("aaa111", "ok", bundle(remote, "aaa111"))
    broken = into / "aaa111"
    (broken / "frames").mkdir(parents=True)
    (broken / "leftover.txt").write_text("x")

    assert pull(backend, into) == 0

    assert (broken / "status.json").is_file()
    assert not (broken / "leftover.txt").exists()


@pytest.mark.parametrize("evil", ["../evil.txt", "frames/../../evil.txt", "/tmp/evil.txt", "\\evil.txt"])
def test_refuses_a_bundle_that_leaves_its_folder(backend, into, evil):
    backend.add("aaa111", "ok", zip_of({"status.json": b'{"status": "ok"}', evil: b"pwned"}))

    assert pull(backend, into) == 1

    assert not (into / "aaa111").exists()
    assert not (into / "evil.txt").exists() and not (into.parent / "evil.txt").exists()
    assert not (into / "pulled.json").exists()
    assert len(backend.bundle_requests()) == 1, "an unsafe bundle is not downloaded again"
    assert not pull_scans.staging_dir(into).exists()


def test_since_keeps_scans_dated_on_or_after_the_day(backend, remote, into):
    backend.add("old111", "ok", bundle(remote, "old111"), date(2026, 11, 30))
    backend.add("new222", "ok", bundle(remote, "new222"), date(2026, 12, 1))
    backend.add("new333", "ok", bundle(remote, "new333"), date(2026, 12, 4))
    backend.add("nodate", "ok", bundle(remote, "nodate"))

    assert pull(backend, into, since=date(2026, 12, 1)) == 0

    assert sorted(p.name for p in into.iterdir() if p.is_dir()) == ["new222", "new333"]


def test_only_finished_scans_unless_all(backend, remote, into):
    for scan_id, status in [("ok1", "ok"), ("inc1", "incomplete"), ("col1", "collecting"), ("fail1", "failed"), ("proc1", "processing")]:
        backend.add(scan_id, status, bundle(remote, scan_id, status))

    pull(backend, into)
    assert sorted(p.name for p in into.iterdir() if p.is_dir()) == ["inc1", "ok1"]

    pull(backend, into, include_all=True)
    assert sorted(p.name for p in into.iterdir() if p.is_dir()) == ["col1", "fail1", "inc1", "ok1", "proc1"]


def test_ids_pick_scans_whatever_their_status(backend, remote, into):
    backend.add("ok1", "ok", bundle(remote, "ok1"))
    backend.add("col1", "collecting", bundle(remote, "col1", "collecting"))

    assert pull(backend, into, ids=["col1", "gone99"]) == 1  # gone99 is not on the server

    assert sorted(p.name for p in into.iterdir() if p.is_dir()) == ["col1"]


def test_dry_run_downloads_nothing(backend, remote, into, capsys):
    backend.add("aaa111", "ok", bundle(remote, "aaa111"), date(2026, 12, 5))

    assert pull(backend, into, dry_run=True) == 0

    assert backend.bundle_requests() == []
    assert not (into / "aaa111").exists()
    assert "would pull" in capsys.readouterr().out


def test_retries_a_failed_download_once(backend, remote, into):
    backend.add("aaa111", "ok", bundle(remote, "aaa111"))
    backend.add("bbb222", "ok", bundle(remote, "bbb222"))
    backend.failures = {"aaa111": [502], "bbb222": [500, 500]}

    assert pull(backend, into) == 1

    assert (into / "aaa111" / "status.json").is_file()
    assert not (into / "bbb222").exists()
    assert backend.bundle_requests().count("/api/scans/bbb222/bundle") == 2


def test_a_missing_scan_or_bad_zip_fails_that_scan_only(backend, remote, into, capsys):
    backend.add("good11", "ok", bundle(remote, "good11"))
    backend.add("gone22", "ok", b"")
    del backend.bundles["gone22"]  # deleted on the server after the listing: 404
    backend.add("junk33", "ok", b"<html>not a zip</html>")

    assert pull(backend, into) == 1

    out = capsys.readouterr().out
    assert "gone22" in out and "This scan does not exist." in out
    assert "not a valid zip" in out
    assert backend.bundle_requests().count("/api/scans/gone22/bundle") == 1
    assert sorted(p.name for p in into.iterdir() if p.is_dir()) == ["good11"]


def test_clear_error_when_the_server_is_unreachable(into, capsys):
    import socket

    with socket.socket() as sock:  # a port nothing listens on
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    assert pull_scans.main(["--server", url, "--into", str(into)]) == 2
    assert f"error: cannot reach {url}" in capsys.readouterr().err


def test_clear_error_for_the_sites_url_instead_of_the_backends(backend, into, capsys):
    backend.list_body = b"<!doctype html><html>...</html>"

    assert pull_scans.main(["--server", backend.url, "--into", str(into), "--token", TOKEN]) == 2
    assert "Pass the backend's URL" in capsys.readouterr().err


def test_the_token_comes_from_the_flag_or_the_environment(backend, remote, into, monkeypatch, capsys):
    backend.add("aaa111", "ok", bundle(remote, "aaa111"))
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert pull_scans.main(["--server", backend.url, "--into", str(into)]) == 2
    assert "Pass the server's admin token" in capsys.readouterr().err
    assert pull_scans.main(["--server", backend.url, "--into", str(into), "--token", "wrong"]) == 2
    assert "Check the token" in capsys.readouterr().err
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    assert pull_scans.main(["--server", backend.url, "--into", str(into), "--dry-run"]) == 0
    assert pull_scans.main(["--server", backend.url, "--into", str(into), "--token", TOKEN]) == 0
    assert (into / "aaa111" / "status.json").is_file()
