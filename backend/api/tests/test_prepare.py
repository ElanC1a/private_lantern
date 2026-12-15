"""Preparing a scan while its frames arrive (api/prepare.py). The COLMAP work itself is faked here;
reconstruction/tests/test_prepare.py tests it."""

import threading
import time

from api import prepare, worker
from reconstruction.prepare import Prepared

from .conftest import fake_process
from .test_video_upload import video_bytes
from .test_xr import upload as upload_xr


class FakePrepare:
    """Stands in for `prepare_scan`: records the calls, extracts `per_call` frames each time."""

    def __init__(self, per_call=10, error=None):
        self.calls = []
        self.per_call, self.error = per_call, error

    def __call__(self, path, options, xr_options, max_frames=None, should_stop=lambda: False):
        self.calls.append((path.name, options.sfm.num_threads, max_frames))
        if self.error:
            raise self.error
        return Prepared(extracted=self.per_call)


def prepare_with(monkeypatch, fake, run=lambda job, *args: job(*args)):
    """Run prepares (conftest.py's `client` drops them) with `fake` in place of COLMAP."""
    monkeypatch.setattr(prepare, "prepare_scan", fake)
    monkeypatch.setattr(prepare, "submit", run)


def add_frames(client, scan_id, jpeg, count):
    for _ in range(count):
        assert client.post(f"/api/scans/{scan_id}/frames", files={"file": ("f.jpg", jpeg)}).status_code == 201


def test_frames_are_prepared_every_batch_with_few_threads(client, jpeg, monkeypatch):
    fake = FakePrepare()
    prepare_with(monkeypatch, fake)
    scan_id = client.post("/api/scans").json()["id"]
    add_frames(client, scan_id, jpeg, 25)
    assert fake.calls == [(scan_id, prepare.THREADS, prepare.MAX_FRAMES)] * 2, "after frames 10 and 20, on few cores"


def test_a_prepare_that_lags_behind_carries_on(client, jpeg, monkeypatch):
    queued = []
    fake = FakePrepare(per_call=prepare.MAX_FRAMES)  # as many as it may: more may be waiting
    prepare_with(monkeypatch, fake, run=lambda job, *args: queued.append((job, args)))
    scan_id = client.post("/api/scans").json()["id"]
    add_frames(client, scan_id, jpeg, 30)
    assert len(queued) == 1, "one prepare queued at a time per scan"
    job, args = queued.pop()
    job(*args)
    assert len(fake.calls) == 1 and len(queued) == 1, "it queued the next one itself"
    fake.per_call = 5
    job, args = queued.pop()
    job(*args)
    assert len(fake.calls) == 2 and not queued, "caught up"


def test_a_failing_prepare_changes_nothing(client, jpeg, monkeypatch):
    fake = FakePrepare(error=RuntimeError("COLMAP crashed"))
    prepare_with(monkeypatch, fake)
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    scan_id = client.post("/api/scans").json()["id"]
    add_frames(client, scan_id, jpeg, 20)
    assert len(fake.calls) == 2
    assert client.post(f"/api/scans/{scan_id}/process").status_code == 202
    assert client.get(f"/api/scans/{scan_id}").json()["status"] == "ok"


def test_processing_stops_a_running_prepare_and_waits_for_it(client, jpeg, monkeypatch):
    events = []
    started, finish = threading.Event(), threading.Event()

    def slow_prepare(path, options, xr_options, max_frames=None, should_stop=lambda: False):
        events.append("prepare started")
        started.set()
        while not should_stop():  # a step of COLMAP work
            time.sleep(0.01)
        events.append("prepare asked to stop")
        finish.wait(5)  # the step it is in still has to finish
        events.append("prepare done")
        return Prepared(extracted=4)

    def process(scan_dir, on_progress=None):
        events.append("process")
        return fake_process("ok")(scan_dir)

    threads = []

    def in_thread(job, *args):
        threads.append(threading.Thread(target=job, args=args))
        threads[-1].start()

    prepare_with(monkeypatch, slow_prepare, run=in_thread)
    monkeypatch.setattr(worker, "process_scan", process)
    scan_id = client.post("/api/scans").json()["id"]
    add_frames(client, scan_id, jpeg, 10)
    assert started.wait(5)
    processing = threading.Thread(target=client.post, args=(f"/api/scans/{scan_id}/process",))
    processing.start()
    processing.join(0.5)
    assert processing.is_alive() and events == ["prepare started", "prepare asked to stop"], "processing waits"
    finish.set()
    processing.join(5)
    assert events == ["prepare started", "prepare asked to stop", "prepare done", "process"]
    assert client.get(f"/api/scans/{scan_id}").json()["status"] == "ok"


def test_no_prepare_while_processing_or_after_it(client, jpeg, monkeypatch):
    fake = FakePrepare()
    queued = []
    prepare_with(monkeypatch, fake, run=lambda job, *args: queued.append((job, args)))
    scan_id = client.post("/api/scans").json()["id"]
    add_frames(client, scan_id, jpeg, 10)
    job, args = queued.pop()
    with prepare.exclusive(scan_id):  # as processing holds it
        job(*args)
    assert fake.calls == [], "processing does that work"

    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    client.post(f"/api/scans/{scan_id}/process")
    job(*args)  # a prepare queued before processing, run after it
    assert fake.calls == []


def test_xr_keyframes_are_prepared(client, jpeg, monkeypatch):
    fake = FakePrepare()
    prepare_with(monkeypatch, fake)
    scan_id = client.post("/api/xr/scans").json()["id"]
    for _ in range(10):
        assert upload_xr(client, scan_id, jpeg).status_code == 201
    assert fake.calls == [(scan_id, prepare.THREADS, prepare.MAX_FRAMES)]


def test_frames_of_a_server_split_video_are_prepared_while_it_is_split(client, tmp_path, monkeypatch):
    fake = FakePrepare()
    prepare_with(monkeypatch, fake)
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    scan_id = client.post("/api/scans").json()["id"]
    client.put(f"/api/scans/{scan_id}/video", content=video_bytes(tmp_path))  # 30 frames
    client.post(f"/api/scans/{scan_id}/video/process")
    assert len(fake.calls) == 3
    assert client.get(f"/api/scans/{scan_id}").json()["status"] == "ok"


def test_deleting_a_scan_waits_for_its_prepare(client, jpeg, monkeypatch):
    fake = FakePrepare()
    queued = []
    prepare_with(monkeypatch, fake, run=lambda job, *args: queued.append((job, args)))
    scan_id = client.post("/api/scans").json()["id"]
    add_frames(client, scan_id, jpeg, 10)
    assert client.delete(f"/api/scans/{scan_id}").status_code == 204
    job, args = queued.pop()
    job(*args)  # queued before the delete: finds no scan, does nothing
    assert fake.calls == []
