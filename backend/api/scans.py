"""/api/scans: one recording of a room, as frames on disk (see reconstruction/scan.py)."""

import errno
import re
import shutil
import threading
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse

from models import ProcessingProgress
from reconstruction import FrameError, Scan, load_preview_info, preview_file
from reconstruction import video
from reconstruction.sfm import SfmOptions

from . import admin, bundle, prepare, store, worker
from .schemas import BundleImportResponse, FrameResponse, ScanResponse, http_error
from .store import ScanState

router = APIRouter(prefix="/api/scans", tags=["scans"])

MAX_FRAME_BYTES = 20 * 1024 * 1024
"""A phone frame is a few MB. Anything much bigger is not a frame."""

MAX_VIDEO_PART_BYTES = 16 * 1024 * 1024
"""A video goes up in parts: small requests pass any proxy's body limit and can be retried."""


def load_scan(scan_id: str) -> tuple[Path, ScanState]:
    """The scan's directory and status; 404 `scan_not_found` (store.NotFound, api/errors.py)."""
    return store.scan_path(scan_id), store.load_scan_state(scan_id)


def scan_response(scan_id: str, path: Path, state: ScanState) -> ScanResponse:
    result = state.result
    return ScanResponse(
        id=scan_id,
        status=state.status,
        num_frames=len(Scan(path).frame_names()),
        num_registered=result.num_registered if result else 0,
        num_points=result.num_points if result else 0,
        error=result.error if result else None,
        progress=state.progress if state.status == "processing" else None,
        preview=load_preview_info(Scan(path)),
    )


class _Lock:
    """A lock that a WeakValueDictionary can hold (a bare threading.Lock cannot be weakly referenced)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()


_scan_locks: "weakref.WeakValueDictionary[str, _Lock]" = weakref.WeakValueDictionary()
_scan_locks_guard = threading.Lock()


@contextmanager
def scan_lock(scan_id: str) -> Iterator[None]:
    """Held from reading a scan's status to queueing its job (the process endpoints) or removing it
    (DELETE): a second request for the same scan (a double tap, a retried POST) waits, then sees
    `processing` and is refused, instead of passing the same check and queueing a second job. Only
    this process: the API runs as one replica. A lock lives as long as someone holds or waits for it."""
    with _scan_locks_guard:
        entry = _scan_locks.get(scan_id)
        if entry is None:
            entry = _scan_locks[scan_id] = _Lock()
    with entry.lock:
        yield


def start_processing(scan_id: str, before: ScanState, state: ScanState, job, *args) -> None:
    """Mark the scan `processing` (`state`) and queue `job(scan_id, *args)`. A full queue
    (worker.Busy, 503) puts the status it had (`before`) back, so the person can simply try again."""
    store.save_scan_state(scan_id, state)
    try:
        worker.enqueue(worker.scan_key(scan_id), job, scan_id, *args)
    except worker.Busy:
        store.save_scan_state(scan_id, before)
        raise


def can_process(state: ScanState) -> bool:
    if state.status in ("collecting", "incomplete"):
        return True
    # "Try processing the scan again": the only failure that is not the recording's fault.
    return state.status == "failed" and state.result is not None and state.result.error.code == "internal_error"


@router.post("", status_code=201)
def create_scan() -> ScanResponse:
    scan_id = store.create_scan()
    path, state = load_scan(scan_id)
    return scan_response(scan_id, path, state)

@router.get("", dependencies=[Depends(admin.require_admin)])
def list_scans() -> list[ScanResponse]:
    """Every scan on the server, for backend/tools/pull_scans.py. Only with the admin token
    (api/admin.py), else 404: the page never lists scans, it knows its own ids."""
    scan_ids = store.list_scans()
    responses = []
    for scan_id in scan_ids:
        path, state = load_scan(scan_id)
        responses.append(scan_response(scan_id, path, state))
    return responses


@router.get("/video-requirements")
def video_requirements() -> dict:
    """What a video needs (reconstruction/video.py, VideoRules): the Upload page checks a video
    with these and lists them. Hard limits refuse a video; `recommended_*` only warn."""
    return {**video.RULES.as_dict(), "mapped_frames": SfmOptions().max_mapped_frames}


@router.get("/{scan_id}")
def get_scan(scan_id: str) -> ScanResponse:
    path, state = load_scan(scan_id)
    return scan_response(scan_id, path, state)


@router.post("/{scan_id}/frames", status_code=201)
def add_frame(
    scan_id: str,
    file: UploadFile = File(...),
    heading: float | None = Form(None),
    tilt: float | None = Form(None),
) -> FrameResponse:
    """Frames can be added while the scan is `collecting` or `incomplete`."""
    path, state = load_scan(scan_id)
    if state.status not in ("collecting", "incomplete"):
        raise http_error(
            409, "scan_not_collecting", f"The scan is {state.status}, so it takes no more frames.", "Create a new scan to record again."
        )
    data = file.file.read(MAX_FRAME_BYTES + 1)
    if len(data) > MAX_FRAME_BYTES:
        raise http_error(413, "frame_too_large", "The frame is larger than 20 MB.", "Send JPEG frames, not raw images.")
    scan = Scan(path)
    try:
        frame = scan.add_frame(data, heading=heading, tilt=tilt)
    except FrameError as error:
        raise http_error(422, error.error.code, error.error.message, error.error.hint)
    num_frames = len(scan.frame_names())
    prepare.frames_added(scan_id, num_frames)
    return FrameResponse(name=frame.name, num_frames=num_frames)


async def write_part(request: Request, file: Path, offset: int, limits: list[tuple[int, Exception]], create: bool = False) -> int:
    """Write the raw body of one part of an upload sent in parts (a video, a scan's zip) into
    `file` from `offset` on, and cut off what came after it (a part sent again overwrites itself and
    the rest). Returns the bytes the file now has.

    The body goes to disk as it arrives, never whole into memory, and every file operation runs in
    the threadpool, so a slow disk holds up neither the event loop nor other requests. `limits`:
    (bytes this part may have, the error when it has more), checked as the bytes arrive, the first
    one crossed wins. A part that fails half-way (too large, the connection lost, the disk full) is
    cut off again at `offset`: the file then holds exactly what came before it, and the part can be
    sent again. The caller checks `offset` and the free space first. `create`: make the file (and
    its folder) if it is not there; otherwise a missing file is FileNotFoundError."""
    out = await run_in_threadpool(_open_at, file, offset, create)
    written = 0
    try:
        async for chunk in request.stream():
            written += len(chunk)
            for limit, error in limits:
                if written > limit:
                    raise error
            await run_in_threadpool(_write_all, out, chunk)
        await run_in_threadpool(out.truncate)
    except BaseException as failure:
        # Right here, not in the threadpool: a truncate takes microseconds, and it must happen
        # also when the request is being cancelled.
        _cut(out, offset)
        if isinstance(failure, OSError) and failure.errno == errno.ENOSPC:
            raise http_error(507, "server_full", "The server ran out of room for the upload.", "Delete scans you no longer need, or try later.")
        raise
    finally:
        out.close()
    return offset + written


def _open_at(file: Path, offset: int, create: bool):
    if create:
        file.parent.mkdir(exist_ok=True)
    # Unbuffered: each chunk is on disk when the next is read (a buffered file keeps the last
    # chunks in memory, 100 kB and more with Python 3.14, and writes them later).
    out = open(file, "r+b" if file.exists() or not create else "wb", buffering=0)
    out.seek(offset)
    return out


def _write_all(out, chunk: bytes) -> None:
    view = memoryview(chunk)
    while view:  # an unbuffered write may take only part of it
        view = view[out.write(view):]


def _cut(out, offset: int) -> None:
    try:
        out.truncate(offset)
    except OSError:
        pass  # the part is lost either way; the offset check tells the page where to go on


def _part_size(request: Request, limit: int) -> int:
    """The bytes a part will bring, for the free space check before it is written: its
    Content-Length when it has one (at most `limit`), else `limit`."""
    try:
        return max(0, min(int(request.headers["content-length"]), limit))
    except (KeyError, ValueError):
        return limit


@router.put("/{scan_id}/video")
async def add_video_part(scan_id: str, request: Request, offset: int = 0) -> dict:
    """One part of a whole video, raw bytes from `offset` on (the browser sends the video itself
    when it cannot decode it). A part sent again overwrites itself, so a failed part can simply be
    retried. Then `POST /video/process` splits it on the server. Answers `{"received": bytes}`."""
    file = await run_in_threadpool(_video_part_target, scan_id, offset, _part_size(request, MAX_VIDEO_PART_BYTES))
    limits = [
        (MAX_VIDEO_PART_BYTES, http_error(413, "video_part_too_large", "A part of the video is larger than 16 MB.", "Send the video in smaller parts.")),
        (video.RULES.max_upload_bytes - offset, http_error(413, "video_too_large", f"The video is larger than {video.RULES.max_upload_bytes / 1e9:.1f} GB.",
                                                           "Record a shorter video, or at 1080p instead of 4K.")),
    ]
    return {"received": await write_part(request, file, offset, limits, create=True)}


def _video_part_target(scan_id: str, offset: int, incoming: int) -> Path:
    """The scan's video file, once the scan, the offset and the free space are checked."""
    path, state = load_scan(scan_id)
    if state.status != "collecting":
        raise http_error(409, "scan_not_collecting", f"The scan is {state.status}, so it takes no video.", "Create a new scan to upload again.")
    file = path / "upload" / "video"
    have = file.stat().st_size if file.is_file() else 0
    if not 0 <= offset <= have:
        raise http_error(409, "video_part_missing", f"The server has the first {have} bytes of the video, not {offset}.", "Send the video from there on.")
    bundle.check_room(path, incoming)  # 507 `server_full`
    return file


@router.post("/{scan_id}/video/process", status_code=202)
def process_video(scan_id: str) -> ScanResponse:
    """Split the uploaded video into frames (reconstruction/video.py), then process the scan as
    `POST /process` does. Poll `GET /api/scans/{id}`: progress stage `video` while it splits."""
    with scan_lock(scan_id):
        path, state = load_scan(scan_id)
        if state.status != "collecting":
            raise http_error(409, "scan_not_processable", f"The scan is {state.status}.", "Create a new scan to record again.")
        if not (path / "upload" / "video").is_file():
            raise http_error(409, "no_video", "No video was uploaded to this scan.", "Upload it with PUT /api/scans/{id}/video first.")
        new = ScanState(status="processing", progress=ProcessingProgress(stage="video", message="Waiting to read the video"))
        start_processing(scan_id, state, new, worker.run_video_scan)
    return scan_response(scan_id, path, new)


@router.post("/{scan_id}/process", status_code=202)
def process(scan_id: str) -> ScanResponse:
    """Start reconstruction in the background and return at once. Poll `GET /api/scans/{id}`."""
    with scan_lock(scan_id):
        path, state = load_scan(scan_id)
        if not can_process(state):
            raise http_error(409, "scan_not_processable", f"The scan is {state.status}.", "Create a new scan to record again.")
        new = ScanState(status="processing")
        start_processing(scan_id, state, new, worker.run_scan)
    return scan_response(scan_id, path, new)


@router.get("/{scan_id}/model", response_class=FileResponse, responses={200: {"description": "The RoomModel as JSON"}})
def get_model(scan_id: str):
    path, state = load_scan(scan_id)
    file = Scan(path).room_model_path
    if state.status != "ok" or not file.is_file():
        raise http_error(409, "scan_not_ready", f"The scan is {state.status}, so it has no 3D model.", "Wait until its status is ok.")
    return FileResponse(file, media_type="application/json")


@router.get("/{scan_id}/preview", response_class=FileResponse, responses={200: {"description": "The newest preview, binary (see reconstruction/preview.py)"}})
def get_preview(scan_id: str):
    """The newest preview of the model: written while processing, step by step, and kept after it.

    Binary: header b"LPV1", version, N points, M cameras (uint32 each, little-endian), then
    float32 N x 3 positions, float32 M x 3 camera centres, uint8 N x 3 colours, and in the final
    preview int8 N x 3 normals (x 127). +y is up. Poll
    `GET /api/scans/{id}` and fetch this when `preview.version` changes.
    """
    path, _ = load_scan(scan_id)
    file = preview_file(Scan(path))
    if not file.is_file():
        raise http_error(404, "no_preview", "There is no preview of this scan yet.", "Process the scan; previews appear within a minute.")
    return FileResponse(file, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("/{scan_id}/cameras", response_class=FileResponse, responses={200: {"description": "Where each frame was taken, as JSON (see reconstruction/photos.py)"}})
def get_cameras(scan_id: str):
    """Every placed frame of the finished model: position, direction and lens, in the coordinates
    of `GET /model`, plus the name of its photo for `GET /frames/{name}`."""
    path, state = load_scan(scan_id)
    file = Scan(path).cameras_path
    if state.status != "ok":
        raise http_error(409, "scan_not_ready", f"The scan is {state.status}, so it has no camera positions yet.", "Wait until its status is ok.")
    if not file.is_file():
        raise http_error(404, "no_cameras", "This scan was processed before camera positions were saved.", "Record the room again to get photos.")
    return FileResponse(file, media_type="application/json")


@router.get("/{scan_id}/frames/{name}", response_class=FileResponse, responses={200: {"description": "One frame as a small JPEG"}})
def get_frame(scan_id: str, name: str):
    """One frame of the finished model as a photo (640 px on the longer side), by the name in
    `GET /cameras`."""
    path, _ = load_scan(scan_id)
    photos = Scan(path).photos_dir
    file = photos / name
    if not re.fullmatch(r"[\w-]+\.jpg", name) or not file.is_file():
        raise http_error(404, "frame_not_found", "This scan has no photo of that name.", "Use a name from GET /api/scans/{id}/cameras.")
    return FileResponse(file, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@router.delete("/{scan_id}", status_code=204)
def delete_scan(scan_id: str) -> Response:
    with scan_lock(scan_id):  # not while a process request for it is between its check and its job
        path, state = load_scan(scan_id)
        # "processing" with no job queued or running for it: left by a job that is gone (a crash that
        # could not even write its status), so nothing will ever finish it. It can go.
        if state.status == "processing" and worker.is_active(worker.scan_key(scan_id)):
            raise http_error(409, "scan_processing", "The scan is being processed.", "Delete it when processing is done.")
        with prepare.exclusive(scan_id):  # a prepare of the scan finishes first (a few seconds)
            shutil.rmtree(path)
    prepare.forget(scan_id)
    return Response(status_code=204)


@router.get("/{scan_id}/bundle", response_class=StreamingResponse, responses={200: {"description": "Zip archive of the scan directory", "content": {"application/zip": {}}}})
def get_scan_bundle(scan_id: str, name: str | None = None) -> StreamingResponse:
    """Everything the scan's directory holds (frames, photos, points, cameras, model, surface, ...)
    as one zip, made while it is sent (no Content-Length). `name`: the file name the browser
    saves it under (the scan's name in My scans), else `scan-<id>.zip`; it also goes into the
    zip's `bundle.json`. POST /bundle takes it back."""
    load_scan(scan_id)  # Validate existence
    return StreamingResponse(
        store.stream_scan_bundle(scan_id, name),
        media_type="application/zip",
        headers={"Content-Disposition": _attachment(_bundle_name(name, scan_id))},
    )


def _bundle_name(name: str | None, scan_id: str) -> str:
    """A safe file name: letters (any language), digits and a few signs; the rest becomes "_"."""
    clean = re.sub(r"[^\w .()\-–]+", "_", name or "").strip(" ._")[:80].strip()
    return f"{clean or f'scan-{scan_id}'}.zip"


def _attachment(filename: str) -> str:
    """Content-Disposition with an ASCII fallback and the UTF-8 name (RFC 6266)."""
    ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


@router.post("/bundle", status_code=201)
def upload_scan_bundle(file: UploadFile = File(...)) -> BundleImportResponse:
    """A zip from `GET /{id}/bundle` (multipart `file`), as a new scan with a new id. Checked
    before and after unpacking (api/bundle.py); a refusal is a 413, 422 or 507 with a `code` the
    page can branch on and a message for the person. Answers the scan, with its `mode`, the `name`
    and the `source_id` the bundle carried (bundles from before 8 Dec 2026 carry neither)."""
    if not (file.filename or "").lower().endswith(".zip"):
        raise http_error(422, "not_a_zip", "Choose a .zip file.", bundle.HINT_DOWNLOAD)
    scan_id, checked = store.unpack_scan_bundle(file.file)  # a bundle.BundleError is the refusal (api/errors.py)
    return _imported(scan_id, checked)


def _imported(scan_id: str, checked: bundle.Bundle) -> BundleImportResponse:
    path, state = load_scan(scan_id)
    return BundleImportResponse(**scan_response(scan_id, path, state).model_dump(), mode=checked.mode, name=checked.name,
                                source_id=checked.source_id, bundle_version=checked.version)


# The same zip in parts, as the page sends it: the deployed ingress refuses a request body over
# 8 MiB (measured 8 Dec 2026, with proxy-body-size 512m in helm/values.yaml), so one POST of a 20-400 MB zip
# never reaches the API. Start an upload, PUT the parts in order, then POST .../finish to import it.

MAX_BUNDLE_PART_BYTES = 16 * 1024 * 1024
"""The page sends 8 MiB parts (frontend/src/api/partUpload.js PART_BYTES)."""

# Here store.NotFound is 404 `bundle_upload_not_found` and a bundle.BundleError the refusal it
# carries (api/errors.py).


@router.post("/bundle/uploads", status_code=201)
def start_bundle_upload(size: int) -> dict:
    """Starts uploading a scan's zip of `size` bytes in parts (413 `bundle_too_large` over 512 MB).
    Answers `{"id": upload id}`. One that is not finished is removed after a day."""
    return {"id": store.create_bundle_upload(size)}


@router.put("/bundle/uploads/{upload_id}")
async def add_bundle_part(upload_id: str, request: Request, offset: int = 0) -> dict:
    """One part of the zip, raw bytes from `offset` on (at most what the server has: 409
    `bundle_part_missing` otherwise; past the declared size: 409 `bundle_size_mismatch`). A part
    sent again overwrites itself and what came after it, so a failed part can simply be retried.
    Answers `{"received": bytes}`."""
    file, room = await run_in_threadpool(store.bundle_part_target, upload_id, offset, _part_size(request, MAX_BUNDLE_PART_BYTES))
    limits = [
        (MAX_BUNDLE_PART_BYTES, http_error(413, "bundle_part_too_large", "A part of the zip is larger than 16 MB.", "Send the zip in smaller parts.")),
        (room, http_error(409, "bundle_size_mismatch", f"The parts are longer than the {offset + room} bytes the upload was started with.", "Upload the zip again.")),
    ]
    try:
        return {"received": await write_part(request, file, offset, limits)}
    except FileNotFoundError:  # cancelled meanwhile
        raise store.NotFound("bundle_upload", upload_id)


@router.post("/bundle/uploads/{upload_id}/finish", status_code=201)
def finish_bundle_upload(upload_id: str) -> BundleImportResponse:
    """Checks and unpacks the uploaded zip as `POST /bundle` does (same answer, same refusals).
    With bytes still missing it is a 409 `bundle_part_missing` and the upload stays; otherwise it
    is gone afterwards, imported or refused."""
    scan_id, checked = store.import_bundle_upload(upload_id)
    return _imported(scan_id, checked)


@router.delete("/bundle/uploads/{upload_id}", status_code=204)
def cancel_bundle_upload(upload_id: str) -> Response:
    """Drops an upload that will not be finished (the page's Cancel)."""
    store.bundle_upload_path(upload_id)  # 404 if there is none
    store.delete_bundle_upload(upload_id)
    return Response(status_code=204)
