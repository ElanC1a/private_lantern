"""Status files on disk. The only API module that reads or writes them (no database).

    <scan dir>/status.json          ScanState: the API's status of a recording
    <comparisons dir>/<id>.json     ComparisonResponse

Files are written atomically, so a reader never sees half a file.
"""

import os
import shutil
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

from pydantic import BaseModel

from models import ProcessingProgress, ReconstructionResult, ScanError
from reconstruction import Scan

from . import bundle, config
from .schemas import ComparisonResponse, ScanStatus

STATUS_FILE = "status.json"


class NotFound(Exception):
    """No scan, comparison or bundle upload with that id (`kind`: "scan", "comparison",
    "bundle_upload"). A route that lets it through answers 404 with that kind's code
    (api/errors.py)."""

    def __init__(self, kind: str, item_id: str):
        super().__init__(f"{kind} {item_id}")
        self.kind = kind


class ScanState(BaseModel):
    status: ScanStatus
    result: ReconstructionResult | None = None
    """What reconstruction reported, once it has run."""
    progress: ProcessingProgress | None = None
    """Where reconstruction is, while the status is `processing`."""


def write_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` so that a reader sees the old file or the new one, never half of
    one: into a temporary file of a name of its own (two writers never share one), then renamed
    over it. The temporary name starts with "." and ends with ".tmp", which the export skips."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def purge() -> None:
    """Delete all scans and comparisons."""
    for dir_path in (config.scans_dir(), config.comparisons_dir()):
        if dir_path.exists():
            shutil.rmtree(dir_path, ignore_errors=True)


# ---------- scans ----------

def list_scans() -> list[str]:
    """Scan ids on disk. Other folders (an upload's `.<id>.<hex>.tmp` while it unpacks, or one left
    behind by a crash) are not scans and would fail `scan_path`."""
    scans = config.scans_dir()
    if not scans.is_dir():
        return []
    return [item.name for item in scans.iterdir() if item.is_dir() and config.ID_PATTERN.fullmatch(item.name)]

def create_scan() -> str:
    scan_id = config.new_id()
    (config.scans_dir() / scan_id).mkdir(parents=True)
    save_scan_state(scan_id, ScanState(status="collecting"))
    return scan_id


def scan_path(scan_id: str) -> Path:
    path = config.scans_dir() / scan_id
    if not config.ID_PATTERN.fullmatch(scan_id) or not path.is_dir():
        raise NotFound("scan", scan_id)
    return path


def load_scan_state(scan_id: str) -> ScanState:
    """A scan directory without a status file (made by the command line tool, say) counts as collecting."""
    file = scan_path(scan_id) / STATUS_FILE
    if not file.is_file():
        return ScanState(status="collecting")
    return ScanState.model_validate_json(file.read_text())


def save_scan_state(scan_id: str, state: ScanState) -> None:
    write_atomic(scan_path(scan_id) / STATUS_FILE, state.model_dump_json())


BUNDLE_CHUNK = 1024 * 1024
STORED_SUFFIXES = {".jpg", ".jpeg", ".png", ".gz", ".zip", ".splat", ".mp4", ".mov", ".webm"}
"""Already compressed (or not worth it): stored as they are, which is much faster than deflating."""


class _Chunks:
    """A write-only file for ZipFile that keeps what was written until it is taken. Having no
    tell() or seek(), ZipFile writes it as a stream (sizes after each file's data)."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []

    def write(self, data) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data, self.parts = b"".join(self.parts), []
        return data


def stream_scan_bundle(scan_id: str, name: str | None = None) -> Iterator[bytes]:
    """The scan directory as a zip, in pieces of about BUNDLE_CHUNK bytes as it is made: memory
    stays small however big the scan (often 100-400 MB), and a download starts at once. Files
    that disappear while it is made (a scan still processing) are left out, so are half-written
    ones (`.<name>.<hex>.tmp`, see write_atomic). First comes `bundle.json` (bundle.py: format version,
    mode, the scan's id and `name`), stored, so a browser can read it without unpacking."""
    path = scan_path(scan_id)
    out = _Chunks()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(bundle.MANIFEST, bundle.manifest(scan_id, bundle.scan_mode(path), load_scan_state(scan_id).status, name), zipfile.ZIP_STORED)
        for file_path in sorted(path.rglob("*")):
            if file_path.name.startswith(".") and file_path.name.endswith(".tmp"):
                continue
            try:
                if not file_path.is_file():
                    continue
                info = zipfile.ZipInfo.from_file(file_path, file_path.relative_to(path))
                info.compress_type = zipfile.ZIP_STORED if file_path.suffix.lower() in STORED_SUFFIXES else zipfile.ZIP_DEFLATED
                with file_path.open("rb") as source, zf.open(info, "w") as target:
                    while data := source.read(BUNDLE_CHUNK):
                        target.write(data)
                        if sum(map(len, out.parts)) >= BUNDLE_CHUNK:
                            yield out.take()
            except FileNotFoundError:
                continue
    yield out.take()


def create_scan_bundle(scan_id: str) -> bytes:
    """Return a zip archive of the scan directory (all in memory: for tests and small scans)."""
    return b"".join(stream_scan_bundle(scan_id))


def unpack_scan_bundle(source: BinaryIO) -> tuple[str, bundle.Bundle]:
    """Check an uploaded bundle (bundle.py), unpack it as a new scan and return its id, with what
    the bundle said about itself. Always a new id: the one in the bundle is only reported back, so
    a zip can never overwrite or stand in for another scan. Raises `bundle.BundleError`; then
    nothing is left on disk."""
    checked = bundle.open_bundle(source)
    scan_id = config.new_id()
    config.scans_dir().mkdir(parents=True, exist_ok=True)
    tmp_path = config.scans_dir() / f".{scan_id}.{uuid.uuid4().hex}.tmp"  # list_scans skips it
    try:
        tmp_path.mkdir()
        bundle.unpack(checked, tmp_path)
        os.rename(tmp_path, config.scans_dir() / scan_id)
    finally:
        checked.zf.close()
        shutil.rmtree(tmp_path, ignore_errors=True)
    return scan_id, checked


# A bundle uploaded in parts (POST /api/scans/bundle/uploads, then PUT each part, then POST
# .../finish to import it): the deployed ingress takes at most 8 MiB per request, a scan's zip is 20-400 MB. The
# parts go into one file in the scans folder, `.bundle-<id>.part`, its declared size into
# `.bundle-<id>.size` (list_scans skips both: not folders, not ids); the import, or a cancel,
# removes them.

BUNDLE_UPLOAD_MAX_AGE_S = 24 * 3600
"""An upload nobody finished (a closed tab) is removed when the next one starts, after a day."""

MAX_OPEN_BUNDLE_UPLOADS = 4
"""Uploads that may be under way at once: each can hold up to 512 MB on the volume until it is
imported. One counts while it received a part in the last BUNDLE_UPLOAD_IDLE_S, so a tab closed
mid-way holds a place for an hour, not for the day until it is removed."""
BUNDLE_UPLOAD_IDLE_S = 3600

_uploads_lock = threading.Lock()
"""Counting the open uploads and adding one is one step: two requests at once cannot both take the
last place."""


def _bundle_upload_file(upload_id: str) -> Path:
    return config.scans_dir() / f".bundle-{upload_id}.part"


def bundle_upload_path(upload_id: str) -> Path:
    """The file of an upload that was started and is not imported or cancelled yet."""
    file = _bundle_upload_file(upload_id)
    if not config.ID_PATTERN.fullmatch(upload_id) or not file.is_file():
        raise NotFound("bundle_upload", upload_id)
    return file


def _bundle_upload_size_file(upload_id: str) -> Path:
    return config.scans_dir() / f".bundle-{upload_id}.size"


def create_bundle_upload(size: int) -> str:
    """A new, empty upload of a zip of `size` bytes; removes those left over for more than a day.
    Raises `bundle.BundleError` when the zip would be empty or too large."""
    if size <= 0:
        raise bundle.BundleError("bundle_empty", "The file is empty.")
    if size > bundle.MAX_BUNDLE_BYTES:
        raise bundle.BundleError("bundle_too_large", f"The file is {size / 1e6:.0f} MB; a scan can be at most {bundle.MAX_BUNDLE_BYTES // 2**20} MB.",
                                 "Scans of one room are 20–400 MB. This one may not be a single scan.", status=413)
    scans = config.scans_dir()
    scans.mkdir(parents=True, exist_ok=True)
    sweep_scan_uploads()
    with _uploads_lock:
        now, open_uploads = time.time(), 0
        for part in scans.glob(".bundle-*.part"):  # written whenever a part comes
            try:
                age = now - part.stat().st_mtime
            except FileNotFoundError:
                continue
            if age > BUNDLE_UPLOAD_MAX_AGE_S:
                delete_bundle_upload(part.name.removeprefix(".bundle-").removesuffix(".part"))
            elif age <= BUNDLE_UPLOAD_IDLE_S:
                open_uploads += 1
        if open_uploads >= MAX_OPEN_BUNDLE_UPLOADS:
            raise bundle.BundleError("too_many_uploads", f"{open_uploads} scans are being uploaded to the server right now.",
                                     "Try again in a few minutes.", status=429)
        bundle.check_room(scans, size)
        upload_id = config.new_id()
        _bundle_upload_size_file(upload_id).write_text(str(size))
        _bundle_upload_file(upload_id).touch()
    return upload_id


SCAN_UPLOAD_MAX_AGE_S = 24 * 3600
"""A video uploaded to a scan that was never processed (a closed tab) is removed after a day."""


def sweep_scan_uploads() -> None:
    """Remove the `upload/` folder (a video sent in parts, up to 3 GB) of scans that will never use
    it: those no longer collecting (the video was split, or the scan failed or was processed
    otherwise), and those collecting whose upload has had no part for a day. A scan being processed
    keeps it: its job may be reading the video. Never raises: it is housekeeping."""
    now = time.time()
    for scan_id in list_scans():
        upload = config.scans_dir() / scan_id / "upload"
        try:
            if not upload.is_dir():
                continue
            status = load_scan_state(scan_id).status
            if status == "processing":
                continue
            newest = max((f.stat().st_mtime for f in upload.iterdir()), default=upload.stat().st_mtime)
            if status != "collecting" or now - newest > SCAN_UPLOAD_MAX_AGE_S:
                shutil.rmtree(upload, ignore_errors=True)
        except Exception:  # vanished meanwhile, or an unreadable status: leave it
            continue


def _declared_size(upload_id: str) -> int:
    try:
        return int(_bundle_upload_size_file(upload_id).read_text())
    except (FileNotFoundError, ValueError):
        raise NotFound("bundle_upload", upload_id)


def bundle_part_target(upload_id: str, offset: int, incoming: int) -> tuple[Path, int]:
    """Where a part of `incoming` bytes from `offset` goes (at most the bytes the server has: a part
    sent again overwrites itself and what came after it), and how many bytes may come from there on
    (the declared size minus `offset`). Raises NotFound, or `bundle.BundleError` when a part is
    missing or the disk has no room. api/scans.py `write_part` writes it."""
    file = bundle_upload_path(upload_id)
    size = _declared_size(upload_id)
    have = file.stat().st_size
    if not 0 <= offset <= have:
        raise bundle.BundleError("bundle_part_missing", f"The server has the first {have} bytes of the zip, not {offset}.",
                                 "Send the zip from there on.", status=409)
    bundle.check_room(file.parent, min(incoming, size - offset))
    return file, size - offset


def import_bundle_upload(upload_id: str) -> tuple[str, bundle.Bundle]:
    """Checks and unpacks a finished upload as `unpack_scan_bundle` does. A part still missing is a
    409 and the upload stays, so the rest can be sent; otherwise it is removed, imported or
    refused. Raises NotFound or `bundle.BundleError`."""
    file = bundle_upload_path(upload_id)
    size, have = _declared_size(upload_id), file.stat().st_size
    if have != size:
        raise bundle.BundleError("bundle_part_missing", f"The server has {have} of the zip's {size} bytes.",
                                 "Send the zip from there on.", status=409)
    try:
        with open(file, "rb") as source:
            return unpack_scan_bundle(source)
    finally:
        delete_bundle_upload(upload_id)


def delete_bundle_upload(upload_id: str) -> None:
    _bundle_upload_file(upload_id).unlink(missing_ok=True)
    _bundle_upload_size_file(upload_id).unlink(missing_ok=True)


# ---------- comparisons ----------


def _comparison_file(comparison_id: str) -> Path:
    file = config.comparisons_dir() / f"{comparison_id}.json"
    if not config.ID_PATTERN.fullmatch(comparison_id) or not file.is_file():
        raise NotFound("comparison", comparison_id)
    return file


def create_comparison(before: str, after: str) -> ComparisonResponse:
    comparison = ComparisonResponse(id=config.new_id(), before=before, after=after, status="processing")
    config.comparisons_dir().mkdir(parents=True, exist_ok=True)
    save_comparison(comparison)
    return comparison


def load_comparison(comparison_id: str) -> ComparisonResponse:
    return ComparisonResponse.model_validate_json(_comparison_file(comparison_id).read_text())


def delete_comparison(comparison_id: str) -> None:
    """Only for one that was never started (the queue was full)."""
    (config.comparisons_dir() / f"{comparison_id}.json").unlink(missing_ok=True)


def save_comparison(comparison: ComparisonResponse) -> None:
    config.comparisons_dir().mkdir(parents=True, exist_ok=True)
    write_atomic(config.comparisons_dir() / f"{comparison.id}.json", comparison.model_dump_json())


def list_comparisons(keep: Callable[[ComparisonResponse], bool] = lambda comparison: True) -> list[ComparisonResponse]:
    """The comparisons `keep` takes, newest first."""
    root = config.comparisons_dir()
    found = [load_comparison(file.stem) for file in root.glob("*.json")] if root.is_dir() else []
    return sorted((c for c in found if keep(c)), key=lambda c: c.created_at, reverse=True)


# ---------- after a restart ----------


def fail_interrupted_jobs() -> None:
    """Jobs run in a thread of this process, so a restart kills them. Mark them failed instead of
    leaving them `processing` forever."""
    error = ScanError(
        code="internal_error",
        message="Processing was interrupted because the server restarted.",
        hint="Process the scan again.",
    )
    for path in (config.scans_dir() / scan_id for scan_id in list_scans()):
        if load_scan_state(path.name).status == "processing":
            result = ReconstructionResult(status="failed", error=error, num_frames=len(Scan(path).frame_names()))
            save_scan_state(path.name, ScanState(status="failed", result=result))
    for comparison in list_comparisons():
        if comparison.status == "processing":
            save_comparison(comparison.model_copy(update={"status": "failed", "error": error}))
    sweep_scan_uploads()  # a video whose split was cut off is of no use now: the scan failed
