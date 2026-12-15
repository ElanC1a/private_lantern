"""GET /api/scans/{id}/bundle: the scan directory as a zip, streamed, and back with POST /bundle
(api/bundle.py: every check an uploaded zip goes through)."""

import io
import json
import os
import re
import shutil
import struct
import warnings
import zipfile
from collections import namedtuple
from pathlib import Path
from urllib.parse import unquote

import pytest

from api import bundle, store

JPEG = b"\xff\xd8\xff\xe0" + b"jpeg data" * 10
PNG = b"\x89PNG\r\n\x1a\n" + b"png data" * 10
OK = {"status": "ok", "result": {"status": "ok", "error": None, "num_frames": 2, "num_registered": 2, "num_points": 1}, "progress": None}
POSE = {"world_from_camera": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]], "focal": [500, 500], "principal_point": [320, 240],
        "width": 640, "height": 480, "time": 1.0, "tracking": True, "depth_size": None}
CAMERA = {"name": "frame_00000.jpg", "position": [0, 0, 0], "rotation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "width": 640, "height": 480,
          "focal": [500, 500], "principal_point": [320, 240]}
XR_INFO = {"method": "combined", "units": "metres", "up": "+y", "origin": [0, 0, 0], "num_frames": 2, "num_registered": 2,
           "num_sparse_points": 1, "num_depth_points": 0, "extent": [1, 1, 1], "seconds": {}}


def code(response) -> str:
    return response.json()["detail"]["code"]


def ar_scan() -> dict[str, bytes]:
    """The files of a finished AR scan, as the export zips them (bundle.json aside)."""
    files = {
        "status.json": json.dumps(OK).encode(),
        "room_model.json": b'{"points": [[0, 0, 0]]}',
        "points.ply": b"ply\n",
        "cameras.json": json.dumps({"cameras": [CAMERA]}).encode(),
        "photos/frame_00000.jpg": JPEG,
        "preview/info.json": b'{"version": 2, "source": "final"}',
        "preview/points.bin": b"LPV1",
        "model_info.json": json.dumps(XR_INFO).encode(),
        "model/images.bin": os.urandom(100),
        "database.db": os.urandom(100),
        "xr/session.json": b'{"kept": 2}',
    }
    for i in range(2):
        files[f"frames/frame_0000{i}.jpg"] = JPEG
        files[f"frames/frame_0000{i}.json"] = b'{"heading": null, "tilt": null, "sharpness": 12.5}'
        files[f"xr/frame_0000{i}.json"] = json.dumps(POSE).encode()
        files[f"xr/frame_0000{i}.depth.png"] = PNG
    return files


def make_zip(files: dict, manifest: dict | None = None, wrap: str = "") -> bytes:
    """`files`: name → bytes, or → ZipInfo-tweaking function returning (info, bytes)."""
    out = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        warnings.simplefilter("ignore")  # duplicate names, on purpose
        if manifest is not None:
            zf.writestr(wrap + "bundle.json", json.dumps({"format": "roomreset-scan", "version": 1, "mode": "AR", **manifest}))
        for name, data in files.items():
            if callable(data):
                info, data = data(zipfile.ZipInfo(wrap + name))
                zf.writestr(info, data)
            else:
                zf.writestr(wrap + name, data)
    return out.getvalue()


def upload(client, data: bytes, filename="scan.zip"):
    return client.post("/api/scans/bundle", files={"file": (filename, data)})


def scans_on_disk(tmp_path) -> list[str]:
    root = tmp_path / "scans"
    return sorted(p.name for p in root.iterdir()) if root.is_dir() else []


def scan_with_files(client, tmp_path) -> str:
    scan_id = client.post("/api/scans").json()["id"]
    path = tmp_path / "scans" / scan_id
    (path / "photos").mkdir()
    (path / "frames").mkdir()
    (path / "frames" / "frame_00000.jpg").write_bytes(JPEG)
    (path / "photos" / "frame_00000.jpg").write_bytes(b"\xff\xd8\xff" + os.urandom(3 * store.BUNDLE_CHUNK + 5))  # several pieces
    (path / "room_model.json").write_text(json.dumps({"points": [[0, 0, 0]] * 3000}))
    (path / "points.ply").write_text("ply\n")
    (path / ".room_model.json.abc.tmp").write_text("half written")
    store.save_scan_state(scan_id, store.ScanState.model_validate({**OK, "result": {**OK["result"], "num_frames": 1, "num_registered": 1}}))
    return scan_id


# ---------- export ----------


def test_bundle_is_the_whole_scan_directory(client, tmp_path):
    scan_id = scan_with_files(client, tmp_path)
    path = tmp_path / "scans" / scan_id
    response = client.get(f"/api/scans/{scan_id}/bundle")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert f'filename="scan-{scan_id}.zip"' in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {"bundle.json", "status.json", "room_model.json", "points.ply", "frames/frame_00000.jpg", "photos/frame_00000.jpg"}  # not the .tmp
        assert zf.read("photos/frame_00000.jpg") == (path / "photos" / "frame_00000.jpg").read_bytes()
        assert zf.getinfo("photos/frame_00000.jpg").compress_type == zipfile.ZIP_STORED
        assert zf.getinfo("room_model.json").compress_type == zipfile.ZIP_DEFLATED


def test_bundle_starts_with_its_manifest(client, tmp_path):
    scan_id = scan_with_files(client, tmp_path)
    with zipfile.ZipFile(io.BytesIO(client.get(f"/api/scans/{scan_id}/bundle", params={"name": "Kitchen"}).content)) as zf:
        first = zf.infolist()[0]
        assert first.filename == "bundle.json" and first.compress_type == zipfile.ZIP_STORED  # a browser reads it unpacked
        manifest = json.loads(zf.read(first))
    assert manifest | {"exported_at": None} == {"format": "roomreset-scan", "version": 1, "scan_id": scan_id, "mode": "Upload",
                                                 "status": "ok", "name": "Kitchen", "exported_at": None}


def test_bundle_streams_in_pieces(client, tmp_path):
    scan_id = scan_with_files(client, tmp_path)
    pieces = list(store.stream_scan_bundle(scan_id))
    assert len(pieces) >= 3 and max(map(len, pieces)) < 2 * store.BUNDLE_CHUNK


def test_bundle_is_saved_under_the_given_name(client, tmp_path):
    scan_id = scan_with_files(client, tmp_path)
    header = client.get(f"/api/scans/{scan_id}/bundle", params={"name": "HG E21 – before/1\r\nX: y"}).headers["content-disposition"]
    assert "\n" not in header and "\r" not in header
    assert header.startswith('attachment; filename="HG E21 _ before_1_X_ y.zip"')  # ASCII fallback
    assert unquote(header.split("filename*=UTF-8''")[1]) == "HG E21 – before_1_X_ y.zip"
    header = client.get(f"/api/scans/{scan_id}/bundle", params={"name": "../.."}).headers["content-disposition"]
    assert f'filename="scan-{scan_id}.zip"' in header


def test_bundle_of_unknown_scan_is_404(client):
    assert client.get("/api/scans/nope/bundle").status_code == 404


# ---------- import ----------


def test_bundle_goes_back_in_as_a_new_scan(client, tmp_path):
    scan_id = scan_with_files(client, tmp_path)
    zip_bytes = client.get(f"/api/scans/{scan_id}/bundle", params={"name": "Kitchen"}).content
    response = upload(client, zip_bytes)
    assert response.status_code == 201
    body = response.json()
    assert body["id"] != scan_id and body["source_id"] == scan_id  # a copy, never the same id
    assert body | {"id": None} == {**client.get(f"/api/scans/{body['id']}").json(), "id": None, "mode": "Upload", "name": "Kitchen",
                                   "source_id": scan_id, "bundle_version": 1}
    original, copy = tmp_path / "scans" / scan_id, tmp_path / "scans" / body["id"]
    files = lambda root: sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and not p.name.endswith(".tmp"))
    assert files(copy) == files(original)  # bundle.json is not stored
    assert all((copy / name).read_bytes() == (original / name).read_bytes() for name in files(original))
    assert client.get(f"/api/scans/{body['id']}/model").status_code == 200


def test_ar_scan_round_trip(client, tmp_path):
    response = upload(client, make_zip(ar_scan()))  # no bundle.json: downloaded before it existed
    assert response.status_code == 201
    body = response.json()
    assert (body["mode"], body["status"], body["num_frames"], body["name"], body["source_id"]) == ("AR", "ok", 2, None, None)
    again = upload(client, client.get(f"/api/scans/{body['id']}/bundle").content)
    assert again.status_code == 201 and again.json()["mode"] == "AR" and again.json()["source_id"] == body["id"]
    assert client.get(f"/api/scans/{again.json()['id']}/cameras").json()["cameras"][0]["name"] == "frame_00000.jpg"


def test_live_scan_and_failed_scan_are_taken(client):
    files = {k: v for k, v in ar_scan().items() if not k.startswith("xr/") and k != "model_info.json"}
    files["live/live.db"] = b"db"
    assert upload(client, make_zip(files)).json()["mode"] == "Live"
    failed = {"status": "failed", "result": {"status": "failed", "error": {"code": "too_few_frames", "message": "m", "hint": "h"}, "num_frames": 2}}
    files = {"status.json": json.dumps(failed).encode(), "frames/frame_00000.jpg": JPEG, "frames/frame_00001.jpg": JPEG}
    response = upload(client, make_zip(files))
    assert response.status_code == 201 and response.json()["status"] == "failed" and response.json()["error"]["code"] == "too_few_frames"


def test_a_zip_of_the_unpacked_folder_is_taken(client):
    files = ar_scan() | {".DS_Store": b"x", "__MACOSX/._status.json": b"x"}
    response = upload(client, make_zip(files, manifest={"name": "Desk\n"}, wrap="Desk 2026-12-07/"))
    assert response.status_code == 201 and response.json()["name"] == "Desk"


def with_info(**fields):
    def tweak(info):
        for key, value in fields.items():
            setattr(info, key, value)
        return info, JPEG
    return tweak


def drop(*names):
    return lambda files: {k: v for k, v in files.items() if k not in names}


def put(**changes):
    return lambda files: files | {k.replace("__", "/").replace("_DOT_", "."): v for k, v in changes.items()}


Case = namedtuple("Case", "code status files manifest", defaults=(422, None, None))

STATE = lambda status, **result: json.dumps({"status": status, "result": {"status": status, "num_frames": 2, **result}}).encode()
ZEROS = lambda info: (setattr(info, "compress_type", zipfile.ZIP_DEFLATED) or info, bytes(3 * 1024 * 1024))
ARCHIVE_CASES = {
    "absolute path": Case("unsafe_path", files=put(**{"/etc/passwd": JPEG})),
    "parent folder": Case("unsafe_path", files=put(**{"frames/../../escape.jpg": JPEG})),
    "backslash": Case("unsafe_path", files=put(**{"..\\escape.jpg": JPEG})),
    "drive letter": Case("unsafe_path", files=put(**{"C:/escape.jpg": JPEG})),
    "odd name": Case("unsafe_path", files=put(**{"frames/a|b.jpg": JPEG})),
    "too deep": Case("unsafe_path", files=put(**{"a/" * 9 + "x": JPEG})),
    "symlink": Case("unsafe_path", files=put(**{"frames/link.jpg": with_info(external_attr=0o120777 << 16)})),
    "device": Case("unsafe_path", files=put(**{"frames/dev": with_info(external_attr=0o020666 << 16)})),
    "file and folder": Case("unsafe_path", files=put(**{"room_model.json/x": JPEG})),
    "bzip2": Case("unsupported_compression", files=put(**{"database.db": with_info(compress_type=zipfile.ZIP_BZIP2)})),
    "zip bomb": Case("zip_bomb", files=put(**{"database.db": ZEROS})),
}
LAYOUT_CASES = {
    "not a scan": Case("not_a_scan", files=lambda f: {"notes.txt": b"hello", "photo.jpg": JPEG}),
    "other manifest": Case("not_a_scan", manifest={"format": "something-else"}),
    "newer version": Case("unsupported_bundle_version", manifest={"version": 2}),
    "bad version": Case("invalid_scan_file", manifest={"version": "1"}),
    "unknown mode": Case("unsupported_mode", manifest={"mode": "Lidar"}),
    "mode and files disagree": Case("invalid_scan_file", manifest={"mode": "Upload"}),
    "manifest not json": Case("invalid_scan_file", files=put(**{"bundle_DOT_json": b"{nope"})),
    "no status": Case("bundle_incomplete", files=drop("status.json")),
    "status not json": Case("invalid_scan_file", files=put(status_DOT_json=b"{nope")),
    "unknown status": Case("invalid_scan_file", files=put(status_DOT_json=b'{"status": "done"}')),
    "ok without result": Case("invalid_scan_file", files=put(status_DOT_json=b'{"status": "ok"}')),
    "failed without error": Case("invalid_scan_file", files=put(status_DOT_json=STATE("failed"))),
    "negative count": Case("invalid_scan_file", files=put(status_DOT_json=STATE("ok", num_points=-1))),
    "still recording": Case("scan_unfinished", files=put(status_DOT_json=b'{"status": "collecting"}')),
    "still processing": Case("scan_unfinished", files=put(status_DOT_json=b'{"status": "processing"}')),
    "no frames": Case("bundle_incomplete", files=lambda f: {k: v for k, v in f.items() if not k.startswith("frames/")}),
    "frames missing": Case("bundle_incomplete", files=drop("frames/frame_00001.jpg")),
    "no model": Case("bundle_incomplete", files=drop("room_model.json")),
    "no points": Case("bundle_incomplete", files=drop("points.ply")),
    "AR without info": Case("bundle_incomplete", files=drop("model_info.json")),
    "AR without poses": Case("bundle_incomplete", files=lambda f: {k: v for k, v in f.items() if not k.startswith("xr/frame_")} | {"xr/session.json": b"{}"}),
}
CONTENT_CASES = {
    "frame not a jpeg": Case("invalid_scan_file", files=put(frames__frame_00001_DOT_jpg=b"GIF89a")),
    "empty photo": Case("invalid_scan_file", files=put(photos__frame_00000_DOT_jpg=b"")),
    "depth not a png": Case("invalid_scan_file", files=put(xr__frame_00000_DOT_depth_DOT_png=JPEG)),
    "frame metadata": Case("invalid_scan_file", files=put(frames__frame_00000_DOT_json=b'{"heading": 1, "evil": 2}')),
    "model not a model": Case("invalid_scan_file", files=put(room_model_DOT_json=b'{"points": "all"}')),
    "cameras": Case("invalid_scan_file", files=put(cameras_DOT_json=b'{"cameras": [{"name": "x.jpg"}]}')),
    "photo missing": Case("bundle_incomplete", files=drop("photos/frame_00000.jpg")),
    "preview info": Case("invalid_scan_file", files=put(preview__info_DOT_json=b'{"version": "new"}')),
    "preview missing": Case("bundle_incomplete", files=drop("preview/points.bin")),
    "xr info": Case("invalid_scan_file", files=put(model_info_DOT_json=b'{"method": "magic"}')),
    "xr pose": Case("invalid_scan_file", files=put(xr__frame_00001_DOT_json=b'{"world_from_camera": [1, 2]}')),
    "xr pose without frame": Case("bundle_incomplete", files=put(xr__frame_00007_DOT_json=json.dumps(POSE).encode())),
    "xr session": Case("invalid_scan_file", files=put(xr__session_DOT_json=b"[1, 2]")),
}


@pytest.mark.parametrize("case", [*ARCHIVE_CASES, *LAYOUT_CASES, *CONTENT_CASES])
def test_bad_bundles_are_refused_and_leave_nothing(client, tmp_path, case):
    expected = ARCHIVE_CASES.get(case) or LAYOUT_CASES.get(case) or CONTENT_CASES[case]
    files = (expected.files or (lambda f: f))(ar_scan())
    response = upload(client, make_zip(files, manifest=expected.manifest))
    assert (response.status_code, code(response)) == (expected.status, expected.code), response.json()
    detail = response.json()["detail"]
    assert detail["message"] and detail["hint"]
    assert scans_on_disk(tmp_path) == []  # no scan, no half-unpacked folder


def test_password_protected(client, tmp_path):
    data = bytearray(make_zip(ar_scan()))
    with zipfile.ZipFile(io.BytesIO(bytes(data))) as zf:  # zipfile cannot encrypt: set the flag in the central directory
        offset = zf.start_dir
        for _ in zf.infolist():
            data[offset + 8] |= 0x1
            name_len, extra_len, comment_len = struct.unpack_from("<HHH", data, offset + 28)
            offset += 46 + name_len + extra_len + comment_len
    response = upload(client, bytes(data))
    assert (response.status_code, code(response)) == (422, "bundle_encrypted")
    assert scans_on_disk(tmp_path) == []


def test_the_same_name_twice(client, tmp_path):
    out = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(out, "w") as zf:
        warnings.simplefilter("ignore")
        for name, content in [*ar_scan().items(), ("status.json", b'{"status": "ok"}')]:  # which one counts?
            zf.writestr(name, content)
    assert code(upload(client, out.getvalue())) == "unsafe_path"
    assert scans_on_disk(tmp_path) == []


def test_not_a_zip(client, tmp_path):
    assert code(upload(client, b"")) == "bundle_empty"
    assert code(upload(client, b"just text")) == "not_a_zip"
    assert code(upload(client, make_zip(ar_scan()), filename="scan.tar")) == "not_a_zip"
    assert code(upload(client, b"MZ" + make_zip(ar_scan()))) == "not_a_zip"  # a program with a zip at its end
    whole = make_zip(ar_scan())
    assert code(upload(client, whole[: len(whole) // 2])) == "not_a_zip"  # cut off
    assert code(upload(client, make_zip({}))) == "bundle_empty"
    assert scans_on_disk(tmp_path) == []


def test_damaged_file_in_the_zip(client, tmp_path):
    frame = b"\xff\xd8\xff" + b"A" * 1000
    data = make_zip(ar_scan() | {"frames/frame_00001.jpg": lambda info: (setattr(info, "compress_type", zipfile.ZIP_STORED) or info, frame)})
    response = upload(client, data.replace(frame, frame[:-1] + b"B"))  # the CRC no longer matches
    assert (response.status_code, code(response)) == (422, "corrupt_bundle")
    assert scans_on_disk(tmp_path) == []


def test_size_limits(client, tmp_path, monkeypatch):
    data = make_zip(ar_scan())
    monkeypatch.setattr(bundle, "MAX_BUNDLE_BYTES", len(data) - 1)
    response = upload(client, data)
    assert (response.status_code, code(response)) == (413, "bundle_too_large")
    monkeypatch.setattr(bundle, "MAX_BUNDLE_BYTES", len(data))
    monkeypatch.setattr(bundle, "MAX_UNPACKED_BYTES", 1000)
    response = upload(client, data)
    assert (response.status_code, code(response)) == (413, "bundle_too_large")
    monkeypatch.setattr(bundle, "MAX_UNPACKED_BYTES", 10**9)
    monkeypatch.setattr(bundle, "MAX_FILES", 5)
    response = upload(client, data)
    assert (response.status_code, code(response)) == (413, "too_many_files")
    assert scans_on_disk(tmp_path) == []


def largest_ar_scan(frames: int) -> dict[str, bytes]:
    """An AR scan with `frames` frames, each with every file the export can hold for it."""
    files = ar_scan()
    for i in range(frames):
        name = f"frame_{i:05d}"
        files |= {f"frames/{name}.jpg": JPEG, f"frames/{name}.json": b"{}", f"xr/{name}.json": json.dumps(POSE).encode(),
                  f"xr/{name}.depth.png": PNG, f"photos/{name}.jpg": JPEG}
    return files


def test_the_largest_ar_scan_goes_in(client, tmp_path):
    from reconstruction.xr.capture import XrLimits

    files = largest_ar_scan(XrLimits.max_frames)
    assert XrLimits.max_frames * bundle.FILES_PER_FRAME < len(files) <= bundle.MAX_FILES
    response = upload(client, make_zip(files, {"scan_id": "big"}))
    assert response.status_code == 201, response.json()
    assert len(list((tmp_path / "scans" / response.json()["id"] / "frames").glob("*.jpg"))) == XrLimits.max_frames


def test_more_files_than_any_scan_holds(client, tmp_path):
    from reconstruction.xr.capture import XrLimits

    files = largest_ar_scan(XrLimits.max_frames) | {f"twin/extra_{i:05d}.bin": b"x" for i in range(bundle.MAX_FILES // 10)}
    response = upload(client, make_zip(files))
    assert (response.status_code, code(response)) == (413, "too_many_files")
    # Folder entries and what an operating system adds do not count; past twice the limit, entries alone refuse it.
    entries = {f"__MACOSX/._{i}": b"" for i in range(2 * bundle.MAX_FILES)}
    response = upload(client, make_zip(ar_scan() | entries))
    assert (response.status_code, code(response)) == (413, "too_many_files")
    assert scans_on_disk(tmp_path) == []


def test_frame_limit_per_mode(client, tmp_path):
    from reconstruction.scan import FrameLimits
    from reconstruction.xr.capture import XrLimits

    upload_scan = {name: data for name, data in largest_ar_scan(FrameLimits.max_frames + 1).items() if not name.startswith("xr/")}
    del upload_scan["model_info.json"]
    response = upload(client, make_zip(upload_scan, {"mode": "Upload"}))
    assert (response.status_code, code(response)) == (422, "invalid_scan_file")
    assert f"at most {FrameLimits.max_frames}" in response.json()["detail"]["message"]
    response = upload(client, make_zip(largest_ar_scan(XrLimits.max_frames + 1)))
    assert (response.status_code, code(response)) == (422, "invalid_scan_file")
    assert f"an AR scan has at most {XrLimits.max_frames}" in response.json()["detail"]["message"]
    assert scans_on_disk(tmp_path) == []


def test_full_disk(client, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda path: namedtuple("usage", "total used free")(10**9, 10**9, 10))
    response = upload(client, make_zip(ar_scan()))
    assert (response.status_code, code(response)) == (507, "server_full")
    assert scans_on_disk(tmp_path) == []


# ---------- import in parts (what the page does) ----------

INGRESS_BODY_LIMIT = 8 * 1024 * 1024
"""What the deployed ingress takes per request (measured 8 Dec 2026: 413 above 8 388 608 bytes).
A scan's zip in one POST never reached the API; the page sends it in parts below this."""

FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "src" / "api"


def start(client, size: int) -> str:
    response = client.post("/api/scans/bundle/uploads", params={"size": size})
    assert response.status_code == 201
    return response.json()["id"]


def put_part(client, upload_id: str, offset: int, data: bytes):
    return client.put(f"/api/scans/bundle/uploads/{upload_id}", params={"offset": offset}, content=data)


def finish(client, upload_id: str):
    return client.post(f"/api/scans/bundle/uploads/{upload_id}/finish")


def upload_in_parts(client, data: bytes, part=INGRESS_BODY_LIMIT):
    upload_id = start(client, len(data))
    for offset in range(0, len(data), part):
        chunk = data[offset:offset + part]
        assert len(chunk) <= INGRESS_BODY_LIMIT
        response = put_part(client, upload_id, offset, chunk)
        assert response.status_code == 200 and response.json() == {"received": offset + len(chunk)}
    return upload_id, finish(client, upload_id)


def test_a_bundle_larger_than_the_ingress_limit_goes_in_in_parts(client, tmp_path):
    scan_id = scan_with_files(client, tmp_path)
    big = b"\xff\xd8\xff" + os.urandom(2 * INGRESS_BODY_LIMIT + 12345)  # stored, so the zip stays this big
    (tmp_path / "scans" / scan_id / "photos" / "frame_00001.jpg").write_bytes(big)
    zip_bytes = client.get(f"/api/scans/{scan_id}/bundle", params={"name": "Kitchen"}).content
    assert len(zip_bytes) > 2 * INGRESS_BODY_LIMIT
    _, response = upload_in_parts(client, zip_bytes)
    assert response.status_code == 201
    body = response.json()
    assert (body["source_id"], body["name"], body["mode"]) == (scan_id, "Kitchen", "Upload") and body["id"] != scan_id
    assert body | {"id": None} == {**client.get(f"/api/scans/{body['id']}").json(), "id": None, "mode": "Upload", "name": "Kitchen",
                                   "source_id": scan_id, "bundle_version": 1}  # as POST /bundle answers
    assert (tmp_path / "scans" / body["id"] / "photos" / "frame_00001.jpg").read_bytes() == big
    assert scans_on_disk(tmp_path) == sorted([scan_id, body["id"]])  # the upload's files are gone


def test_parts_sent_again_or_out_of_order(client, tmp_path):
    data = make_zip(ar_scan())
    upload_id = start(client, len(data))
    half = len(data) // 2
    assert put_part(client, upload_id, 0, data[:half]).json() == {"received": half}
    assert put_part(client, upload_id, 0, data[:half]).json() == {"received": half}  # a retry overwrites itself
    response = put_part(client, upload_id, half + 1, data[half + 1:])  # a gap
    assert (response.status_code, code(response)) == (409, "bundle_part_missing")
    response = finish(client, upload_id)  # not all there yet: refused, and the upload stays
    assert (response.status_code, code(response)) == (409, "bundle_part_missing")
    response = put_part(client, upload_id, half, data[half:] + b"x")  # more than declared
    assert (response.status_code, code(response)) == (409, "bundle_size_mismatch")
    assert put_part(client, upload_id, half, data[half:]).json() == {"received": len(data)}
    response = finish(client, upload_id)
    assert response.status_code == 201 and response.json()["mode"] == "AR"


def test_too_large_or_empty_is_refused_at_the_start(client, tmp_path):
    response = client.post("/api/scans/bundle/uploads", params={"size": bundle.MAX_BUNDLE_BYTES + 1})
    assert (response.status_code, code(response)) == (413, "bundle_too_large")
    response = client.post("/api/scans/bundle/uploads", params={"size": 0})
    assert (response.status_code, code(response)) == (422, "bundle_empty")
    assert client.post("/api/scans/bundle/uploads").status_code == 422  # no size
    assert scans_on_disk(tmp_path) == []


def test_the_zip_checks_run_after_the_parts_and_leave_nothing(client, tmp_path):
    whole = make_zip(ar_scan())
    upload_id, response = upload_in_parts(client, whole[: len(whole) // 2], part=1000)  # cut off
    assert (response.status_code, code(response)) == (422, "not_a_zip")
    assert scans_on_disk(tmp_path) == []  # refused: the upload is gone too
    for method in ("put", "post", "delete"):
        url = f"/api/scans/bundle/uploads/{upload_id}" + ("/finish" if method == "post" else "")
        response = getattr(client, method)(url)
        assert (response.status_code, code(response)) == (404, "bundle_upload_not_found")
    _, response = upload_in_parts(client, make_zip(ar_scan() | {"../evil.json": b"{}"}), part=1000)
    assert (response.status_code, code(response)) == (422, "unsafe_path")
    assert scans_on_disk(tmp_path) == []
    assert client.post("/api/scans/bundle/uploads/..%2F..%2Fetc/finish").status_code == 404


def test_a_cancelled_upload_leaves_nothing(client, tmp_path):
    data = make_zip(ar_scan())
    upload_id = start(client, len(data))
    put_part(client, upload_id, 0, data[:100])
    assert client.delete(f"/api/scans/bundle/uploads/{upload_id}").status_code == 204
    assert scans_on_disk(tmp_path) == []
    response = put_part(client, upload_id, 100, data[100:])
    assert (response.status_code, code(response)) == (404, "bundle_upload_not_found")


def test_a_part_larger_than_16_mb_is_refused(client, tmp_path):
    upload_id = start(client, 100 * 1024 * 1024)
    response = put_part(client, upload_id, 0, b"\0" * (16 * 1024 * 1024 + 1))
    assert (response.status_code, code(response)) == (413, "bundle_part_too_large")


def test_an_upload_nobody_finished_is_removed_after_a_day(client, tmp_path, admin):
    old = start(client, 1000)
    put_part(client, old, 0, b"PK\3\4")
    for suffix in (".part", ".size"):
        os.utime(tmp_path / "scans" / f".bundle-{old}{suffix}", (0, 0))
    recent = start(client, 1000)
    assert scans_on_disk(tmp_path) == sorted([f".bundle-{recent}.part", f".bundle-{recent}.size"])
    assert client.get("/api/scans", headers=admin).status_code == 200  # the upload's files are no scans
    assert (put_part(client, old, 0, b"x").status_code, put_part(client, recent, 0, b"x").status_code) == (404, 200)


def test_the_page_sends_parts_below_the_ingress_limit():
    """The page's side of it: api/partUpload.js (run by frontend/scripts/test-part-upload.mjs)."""
    source = (FRONTEND / "partUpload.js").read_text()
    match = re.search(r"export const PART_BYTES = (\d+) \* 1024 \* 1024;", source)
    assert match and int(match[1]) * 1024 * 1024 <= INGRESS_BODY_LIMIT
    scans = (FRONTEND / "scans.js").read_text()
    assert "/api/scans/bundle/uploads" in scans and "FormData" not in scans  # never the whole zip in one request


def test_parts_are_refused_when_the_disk_is_full(client, monkeypatch):
    upload_id = start(client, 1000)
    assert put_part(client, upload_id, 0, b"PK\3\4").status_code == 200
    monkeypatch.setattr(shutil, "disk_usage", lambda path: namedtuple("usage", "total used free")(10**12, 10**12, 10))
    response = put_part(client, upload_id, 4, b"more")
    assert (response.status_code, code(response)) == (507, "server_full")
    response = client.post("/api/scans/bundle/uploads", params={"size": 1000})
    assert (response.status_code, code(response)) == (507, "server_full")


def test_at_most_four_uploads_at_once(client, tmp_path):
    uploads = [start(client, 1000) for _ in range(store.MAX_OPEN_BUNDLE_UPLOADS)]
    response = client.post("/api/scans/bundle/uploads", params={"size": 1000})
    assert (response.status_code, code(response)) == (429, "too_many_uploads")

    # One that got no part for an hour (a closed tab) no longer holds a place; it can still go on.
    idle = tmp_path / "scans" / f".bundle-{uploads[0]}.part"
    os.utime(idle, (idle.stat().st_mtime - store.BUNDLE_UPLOAD_IDLE_S - 60,) * 2)
    start(client, 1000)
    assert put_part(client, uploads[0], 0, b"PK\3\4").status_code == 200  # 5 under way now: none is cut off
    assert client.post("/api/scans/bundle/uploads", params={"size": 1000}).status_code == 429

    for upload_id in uploads[1:3]:  # cancelled: their places are free
        client.delete(f"/api/scans/bundle/uploads/{upload_id}")
    start(client, 1000)


def test_only_the_allowlist_is_unpacked(client, tmp_path):
    """Caches (COLMAP's database and models, the live session's files, the twin's) and anything
    unknown stay out: they are rebuilt from the frames when needed."""
    caches = {"database.db": b"db", "pairs.txt": b"a b\n", "sparse/0/images.bin": b"x", "twin/v1/scene.json": b"{}",
              "notes.txt": b"hello", "xr/other.bin": b"x", "frames/other.jpg": JPEG, "preview/old.bin": b"x"}
    response = upload(client, make_zip(ar_scan() | caches))
    assert response.status_code == 201
    copy = tmp_path / "scans" / response.json()["id"]
    on_disk = sorted(str(p.relative_to(copy)).replace("\\", "/") for p in copy.rglob("*") if p.is_file())
    assert on_disk == sorted(name for name in ar_scan() if name != "database.db")
    assert (copy / "model" / "images.bin").is_file()  # the final model is kept

    live = {k: v for k, v in ar_scan().items() if not k.startswith("xr/") and k != "model_info.json"}
    live |= {"live/live.db": b"db", "live/sparse/0/images.bin": b"x", "live/snapshot.db": b"db"}
    body = upload(client, make_zip(live)).json()
    copy = tmp_path / "scans" / body["id"]
    assert body["mode"] == "Live" and (copy / "live").is_dir() and not any((copy / "live").iterdir())
    assert bundle.scan_mode(copy) == "Live"  # so its export says Live again
