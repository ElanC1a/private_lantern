"""Whole videos: uploaded in parts, split on the server (reconstruction/video.py), then processed."""

import cv2
import numpy as np

from api import store, worker

from .conftest import fake_process


def code(response):
    return response.json()["detail"]["code"]


def video_bytes(tmp_path, seconds=3, fps=10) -> bytes:
    path = tmp_path / "room.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (640, 480))
    rng = np.random.default_rng(0)
    for _ in range(seconds * fps):
        writer.write(cv2.resize(rng.integers(0, 255, (60, 80, 3), dtype=np.uint8), (640, 480), interpolation=cv2.INTER_NEAREST))
    writer.release()
    return path.read_bytes()


def test_requirements_are_served(client):
    rules = client.get("/api/scans/video-requirements").json()
    assert rules["min_seconds"] == 2 and rules["max_seconds"] == 1800 and rules["min_short_side"] == 360
    assert rules["max_frames"] == 900 and rules["frames_per_second"] == 3


def test_video_in_parts_is_split_then_processed(client, tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "process_scan", fake_process("ok"))
    data = video_bytes(tmp_path)
    scan_id = client.post("/api/scans").json()["id"]
    url = f"/api/scans/{scan_id}/video"
    half = len(data) // 2
    assert client.put(f"{url}?offset=0", content=data[:half]).json() == {"received": half}
    assert client.put(f"{url}?offset=0", content=data[:half]).json() == {"received": half}  # a retried part
    gap = client.put(f"{url}?offset={half + 10}", content=data[half:])
    assert gap.status_code == 409 and code(gap) == "video_part_missing"
    assert client.put(f"{url}?offset={half}", content=data[half:]).json() == {"received": len(data)}

    response = client.post(f"{url}/process")
    assert response.status_code == 202
    body = client.get(f"/api/scans/{scan_id}").json()
    assert body["status"] == "ok" and body["num_frames"] == 30  # 3 s at 10 per second
    assert not (store.scan_path(scan_id) / "upload").exists()  # the video is deleted once split


def test_unusable_video_fails_the_scan(client):
    scan_id = client.post("/api/scans").json()["id"]
    client.put(f"/api/scans/{scan_id}/video", content=b"not a video")
    client.post(f"/api/scans/{scan_id}/video/process")
    body = client.get(f"/api/scans/{scan_id}").json()
    assert body["status"] == "failed" and body["error"]["code"] == "video_unusable"


def test_video_limits(client, monkeypatch):
    from api import scans

    scan_id = client.post("/api/scans").json()["id"]
    missing = client.post(f"/api/scans/{scan_id}/video/process")
    assert missing.status_code == 409 and code(missing) == "no_video"
    monkeypatch.setattr(scans, "MAX_VIDEO_PART_BYTES", 10)
    big = client.put(f"/api/scans/{scan_id}/video", content=b"x" * 11)
    assert big.status_code == 413 and code(big) == "video_part_too_large"


def full_disk(monkeypatch, free: int = 10) -> None:
    import shutil
    from collections import namedtuple

    monkeypatch.setattr(shutil, "disk_usage", lambda path: namedtuple("usage", "total used free")(10**12, 10**12, free))


def test_a_part_is_refused_when_the_disk_is_full(client, monkeypatch):
    scan_id = client.post("/api/scans").json()["id"]
    assert client.put(f"/api/scans/{scan_id}/video", content=b"first").json() == {"received": 5}
    full_disk(monkeypatch)
    response = client.put(f"/api/scans/{scan_id}/video?offset=5", content=b"second")
    assert (response.status_code, code(response)) == (507, "server_full")
    assert (store.scan_path(scan_id) / "upload" / "video").read_bytes() == b"first"  # nothing written


def test_videos_nobody_will_use_are_swept(client, monkeypatch):
    """A video left in a scan that is no longer collecting, or collecting but untouched for a day,
    is removed when a scan zip upload starts, and after a restart."""
    import os

    def with_video(status: str, age_s: float = 0) -> str:
        scan_id = client.post("/api/scans").json()["id"]
        client.put(f"/api/scans/{scan_id}/video", content=b"video")
        store.save_scan_state(scan_id, store.ScanState(status=status))
        video = store.scan_path(scan_id) / "upload" / "video"
        os.utime(video, (video.stat().st_mtime - age_s,) * 2)
        return scan_id

    fresh, old = with_video("collecting"), with_video("collecting", age_s=2 * 24 * 3600)
    done, busy = with_video("ok"), with_video("processing")
    assert client.post("/api/scans/bundle/uploads", params={"size": 100}).status_code == 201
    has_video = lambda scan_id: (store.scan_path(scan_id) / "upload").exists()
    assert [has_video(i) for i in (fresh, old, done, busy)] == [True, False, False, True]

    store.fail_interrupted_jobs()  # a restart: the processing scan's split was cut off, it failed
    assert [has_video(i) for i in (fresh, busy)] == [True, False]


class StreamedBody:
    """A request whose body comes in chunks; `seen` records what the file held before each next
    chunk was handed over."""

    def __init__(self, file, chunks):
        self.file, self.chunks, self.seen, self.headers = file, chunks, [], {}

    async def stream(self):
        for chunk in self.chunks:
            yield chunk
            self.seen.append(self.file.read_bytes() if self.file.exists() else None)


def test_a_part_goes_to_disk_as_it_arrives(tmp_path):
    import asyncio

    from api.scans import write_part

    file = tmp_path / "upload" / "video"
    a, b, c = (bytes([n]) * 100_000 for n in (1, 2, 3))  # larger than the file's own small buffer
    body = StreamedBody(file, [a, b, c])
    assert asyncio.run(write_part(body, file, 0, [(10**6, RuntimeError())], create=True)) == 300_000
    assert [len(seen) for seen in body.seen] == [100_000, 200_000, 300_000]  # on disk before the next chunk came
    assert file.read_bytes() == a + b + c

    body = StreamedBody(file, [b"XX", b"YY"])  # sent again from 2: overwrites, cuts off the rest
    assert asyncio.run(write_part(body, file, 2, [(100, RuntimeError())])) == 6
    assert file.read_bytes() == a[:2] + b"XXYY"


def test_a_part_that_fails_half_way_leaves_what_came_before(tmp_path):
    import asyncio

    import pytest

    from api.scans import write_part

    file = tmp_path / "video"
    file.write_bytes(b"before")
    body = StreamedBody(file, [b"12345", b"67890"])
    with pytest.raises(ValueError):
        asyncio.run(write_part(body, file, 6, [(8, ValueError("too large"))]))
    assert file.read_bytes() == b"before"
    with pytest.raises(FileNotFoundError):  # an upload that is gone is not made again
        asyncio.run(write_part(StreamedBody(file, [b"x"]), tmp_path / "gone", 0, []))
    assert not (tmp_path / "gone").exists()


def test_a_part_over_the_limit_is_cut_back(client, monkeypatch):
    from api import scans

    scan_id = client.post("/api/scans").json()["id"]
    assert client.put(f"/api/scans/{scan_id}/video", content=b"first").json() == {"received": 5}
    monkeypatch.setattr(scans, "MAX_VIDEO_PART_BYTES", 10)
    response = client.put(f"/api/scans/{scan_id}/video?offset=5", content=b"x" * 11)
    assert (response.status_code, code(response)) == (413, "video_part_too_large")
    assert (store.scan_path(scan_id) / "upload" / "video").read_bytes() == b"first"
