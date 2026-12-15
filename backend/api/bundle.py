"""Scan bundles: a scan as one zip (GET /api/scans/{id}/bundle) and back (POST /api/scans/bundle).

A bundle is the scan directory as it is on disk, plus `bundle.json`, written first by the export and
never stored in a scan directory:

    {"format": "roomreset-scan", "version": 1, "scan_id": "...", "mode": "AR" | "Live" | "Upload",
     "status": "ok", "name": "HG E5", "exported_at": "2026-12-08T12:00:00+00:00"}

Bundles from before the manifest have none: they count as version 1, their mode is read from
their files. A zip of the unpacked folder (one folder at the top, as "Compress" makes it) is
accepted too.

An uploaded bundle is untrusted. Before anything is written, `open_bundle` checks the archive
(a real zip; size, number of files and packing ratio; no absolute paths, `..`, symlinks or
other odd entries) and the layout its file names show (status.json, frames, what the mode and the
status need). `check_files` then reads what was unpacked (every JSON file the API or processing
reads, the image signatures). Every rejection is a `BundleError` with a stable code and a message
for the person importing.

The layout, per mode (`scan_mode`), as reconstruction/scan.py and reconstruction/xr/ write it:

| Mode   | Recognised by | Needs |
|--------|---------------|-------|
| all    |               | status.json; frames/frame_00000.jpg, ... (at least as many as status.json counts) |
| AR     | xr/           | xr/frame_*.json (pose and lens) for its frames; model_info.json once ok |
| Live   | live/         | (live/ is the live service's scratch space) |
| Upload | neither       | |
| ok     |               | room_model.json, points.ply; cameras.json + photos/ and preview/ checked if there |

Only finished scans are taken (ok, incomplete, failed): a scan still collecting frames or being
processed has no job here that would ever finish it.

Only the files on the allowlist of the scan's mode (`ALLOWED_ALL`, `ALLOWED`) are unpacked; anything
else in the zip is left out without a word. Left out on purpose are the caches that processing and
the twin derive from the frames and rebuild when they need them: COLMAP's `database.db`,
`pairs.txt` and `sparse/`, the live session's files in `live/` (`live.db`, its rough model; a Live
scan gets an empty `live/`, which is what marks it Live), the twin's `twin/`. They are large, an
untrusted SQLite database or COLMAP model would be read by native code, and a stale cache would be
trusted as it is.
"""

import json
import re
import shutil
import stat
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Literal

from pydantic import BaseModel, Field, ValidationError

from models import PreviewInfo, RoomModel
from reconstruction.scan import FrameLimits
from reconstruction.xr.capture import XrLimits

from . import config

FORMAT = "roomreset-scan"
VERSION = 1
"""The bundle version this server writes and the newest it reads."""
MANIFEST = "bundle.json"

Mode = Literal["AR", "Live", "Upload"]
MODES = ("AR", "Live", "Upload")

MAX_BUNDLE_BYTES = 512 * 1024 * 1024
"""The zip as uploaded. Real scans are 20-400 MB. The page sends it in 8 MiB parts
(POST /api/scans/bundle/uploads): the deployed ingress takes at most 8 MiB per request."""
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
"""All files unpacked. Scans hold JPEGs and PNGs, which hardly shrink in a zip. The largest AR scan
(2000 frames) stays far below: an AR keyframe takes about 120-130 kB with its depth map and photo,
a depth-only frame 30-50 kB, COLMAP's database about 200 kB per keyframe; about 0.4 GB for 800
keyframes and 1200 depth-only frames, under 1 GB if all 2000 were keyframes."""
FILES_PER_FRAME = 5
"""What the export holds per frame, at most: frames/frame_N.jpg and .json (every scan), in AR
xr/frame_N.json and xr/frame_N.depth.png (when the phone had depth), and photos/frame_N.jpg for a
frame placed in the model. So 3 for Upload and Live, 5 for an AR keyframe, 4 for an AR depth-only
frame (not in the model, so no photo)."""
OTHER_FILES = 1000
"""Everything else in a scan directory: bundle.json, status.json, room_model.json, points.ply,
cameras.json, model_info.json, database.db, pairs.txt, preview/, model/ and every COLMAP
sub-model under sparse/ (5 files each), xr/session.json and room_map.json, twin/, live/. A real AR
export of 167 frames holds 26 of them."""
MAX_FILES = max(FrameLimits.max_frames, XrLimits.max_frames) * FILES_PER_FRAME + OTHER_FILES
"""Files a scan's zip can hold (11,000): the most frames a scan can have (an AR scan's 2000) with
all their files, plus the rest. Folder entries and what an operating system adds (__MACOSX/,
.DS_Store) do not count; the zip itself may hold twice as many entries in all."""
MAX_RATIO = 200
"""Unpacked / packed size of one file over RATIO_MIN_BYTES. Real scan files reach about 15; a zip
bomb reaches 1000."""
RATIO_MIN_BYTES = 1024 * 1024
MAX_DEPTH = 8
"""Folders deep: the deepest real path is live/sparse/0/images.bin."""
MAX_JSON_BYTES = 64 * 1024 * 1024
"""room_model.json of a large room is a few MB."""
MAX_MANIFEST_BYTES = 64 * 1024
DISK_MARGIN_BYTES = 512 * 1024 * 1024
"""Left free on the volume after an import or an uploaded part, for scans that are still recording
(and for status files: a full volume would break every scan, not only the upload)."""

STATUS_FILE = "status.json"
FRAME = re.compile(r"frame_\d{5}\.jpg")
PHOTO = re.compile(r"[\w-]+\.jpg")
"""What GET /api/scans/{id}/frames/{name} serves."""
SAFE_PART = re.compile(r"[\w][\w .+()-]*")
"""One part of a path: letters (any script), digits, and a few signs; never `..` or a leading dot."""
IGNORED_PARTS = ("__MACOSX", ".DS_Store", "Thumbs.db", "desktop.ini")
"""Added by an operating system when a person unpacks and packs a bundle again."""
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

ALLOWED_ALL = (
    re.compile(r"status\.json"),
    re.compile(r"frames/frame_\d{5}\.(jpg|json)"),
    re.compile(r"room_model\.json"),
    re.compile(r"points\.ply"),
    re.compile(r"cameras\.json"),
    re.compile(r"photos/[\w-]+\.jpg"),
    re.compile(r"preview/(info\.json|points\.bin)"),
    re.compile(r"model/[\w.-]+\.(bin|txt)"),  # COLMAP's final model (reconstruction/__init__.py); only the audit tools read it
)
"""Paths unpacked for every mode: what the API, the viewer, processing and the twin read."""
ALLOWED: dict[str, tuple[re.Pattern, ...]] = {
    "AR": (re.compile(r"model_info\.json"), re.compile(r"xr/frame_\d{5}\.(json|depth\.png)"), re.compile(r"xr/(session|room_map)\.json")),
    "Live": (),
    "Upload": (),
}
"""Paths unpacked in addition, per mode (AR: reconstruction/xr/capture.py)."""


def allowed(path: str, mode: Mode) -> bool:
    """The file at `path` (in the scan directory) is unpacked for a scan of this mode."""
    return any(pattern.fullmatch(path) for pattern in ALLOWED_ALL + ALLOWED[mode])


HINT_DOWNLOAD ="Use a .zip from “Download scan” on a scan’s page, as it was downloaded."


class BundleError(Exception):
    """Why an uploaded bundle was refused: `http_error(status, code, message, hint)`."""

    def __init__(self, code: str, message: str, hint: str = HINT_DOWNLOAD, status: int = 422):
        super().__init__(message)
        self.code, self.message, self.hint, self.status = code, message, hint, status


def check_room(directory: Path, incoming: int) -> None:
    """Raise 507 `server_full` unless `incoming` more bytes leave DISK_MARGIN_BYTES free on the
    volume of `directory` (which must exist): checked before an import is unpacked and before each
    part of an upload (a video, a scan's zip) is written."""
    if shutil.disk_usage(directory).free < incoming + DISK_MARGIN_BYTES:
        raise BundleError("server_full", "The server has no room for this right now.", "Delete scans you no longer need, or try later.", status=507)


def scan_mode(root: Path) -> Mode:
    """How the scan was recorded, from what is in its directory (see the table above)."""
    if (root / "xr").is_dir():
        return "AR"
    if (root / "live").is_dir():
        return "Live"
    return "Upload"


def manifest(scan_id: str, mode: Mode, status: str, name: str | None) -> bytes:
    data = {"format": FORMAT, "version": VERSION, "scan_id": scan_id, "mode": mode, "status": status,
            "name": clean_name(name), "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return json.dumps(data, ensure_ascii=False, indent=2).encode()


def clean_name(name) -> str | None:
    """A name from a manifest, for My scans: text without control characters, at most 120 long."""
    if not isinstance(name, str):
        return None
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", name).strip()[:120].strip()
    return name or None


# ---------- the archive ----------


@dataclass
class Bundle:
    """An uploaded zip that passed `open_bundle`: what to unpack where, and what it is."""

    zf: zipfile.ZipFile
    members: dict[str, zipfile.ZipInfo]
    """Path in the scan directory → its entry, only for the files on the allowlist (`allowed`).
    Only files; folders are made as needed."""
    mode: Mode
    status: str
    version: int = VERSION
    name: str | None = None
    source_id: str | None = None
    """The id the scan had where it was downloaded (from the manifest). Never reused."""
    unpacked_bytes: int = 0
    frames: list[str] = field(default_factory=list)


def open_bundle(source: BinaryIO) -> Bundle:
    """Check the archive and its layout without unpacking it. `source`: the upload, seekable."""
    source.seek(0, 2)
    size = source.tell()
    source.seek(0)
    if size == 0:
        raise BundleError("bundle_empty", "The file is empty.")
    if size > MAX_BUNDLE_BYTES:
        raise BundleError("bundle_too_large", f"The file is {size / 1e6:.0f} MB; a scan can be at most {MAX_BUNDLE_BYTES // 2**20} MB.",
                          "Scans of one room are 20–400 MB. This one may not be a single scan.", status=413)
    head = source.read(4)
    source.seek(0)
    # A zip starts with a file entry (or is empty). Data in front of it (a self-extracting program,
    # say) would pass zipfile, which reads from the end.
    if head not in (b"PK\x03\x04", b"PK\x05\x06"):
        raise BundleError("not_a_zip", "This file is not a zip archive.")
    try:
        zf = zipfile.ZipFile(source)
        infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, EOFError):
        raise BundleError("not_a_zip", "This file is not a readable zip archive: it may be cut off or damaged.",
                          "Download the scan again; the zip may not have finished downloading.")
    try:
        return _check(zf, infos)
    except BaseException:
        zf.close()
        raise


def _check(zf: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> Bundle:
    if not infos:
        raise BundleError("bundle_empty", "The zip archive is empty.")
    if len(infos) > 2 * MAX_FILES:  # before looking at each entry: room for a folder or __MACOSX/ entry per file
        raise BundleError("too_many_files", f"The zip holds {len(infos):,} entries; a scan has at most {MAX_FILES:,} files.", status=413)

    entries: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        parts = _parts(info)
        if parts is None:
            continue
        path = "/".join(parts)
        if path in entries:
            raise BundleError("unsafe_path", f"The zip holds “{path}” twice.")
        entries[path] = info

    if len(entries) > MAX_FILES:
        raise BundleError("too_many_files", f"The zip holds {len(entries):,} files; a scan has at most {MAX_FILES:,}.", status=413)
    entries = _unwrap(entries)
    folders = {"/".join(p.split("/")[:i]) for p in entries for i in range(1, p.count("/") + 1)}
    if clash := next((p for p in entries if p in folders), None):
        raise BundleError("unsafe_path", f"“{clash}” is both a file and a folder in the zip.")

    total = 0
    for path, info in entries.items():
        if info.flag_bits & 0x1:
            raise BundleError("bundle_encrypted", "The zip is password-protected.", "Pack the scan again without a password.")
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BundleError("unsupported_compression", f"“{path}” is packed with a method this server does not read.",
                              "Pack the scan again as a plain zip (Deflate), or use the zip as it was downloaded.")
        if info.file_size > RATIO_MIN_BYTES and info.file_size > MAX_RATIO * max(info.compress_size, 1):
            raise BundleError("zip_bomb", f"“{path}” unpacks to {info.file_size / max(info.compress_size, 1):.0f} times its size, "
                              "far more than any scan file.", "This is not a scan.")
        total += info.file_size
    if total > MAX_UNPACKED_BYTES:
        raise BundleError("bundle_too_large", f"The zip unpacks to {total / 1e9:.1f} GB; a scan can be at most "
                          f"{MAX_UNPACKED_BYTES / 2**30:.0f} GB.", "This is not a single scan.", status=413)

    meta = _manifest(zf, entries.pop(MANIFEST, None))
    claimed_mode = meta.pop("mode", None)
    bundle = Bundle(zf=zf, members=entries, mode="Upload", status="", unpacked_bytes=total, **meta)
    _check_layout(bundle, claimed_mode)  # on all the names: `xr/` and `live/` tell the mode
    bundle.members = {path: info for path, info in entries.items() if allowed(path, bundle.mode)}
    bundle.unpacked_bytes = sum(info.file_size for info in bundle.members.values())
    return bundle


def _parts(info: zipfile.ZipInfo) -> list[str] | None:
    """The entry's path as safe parts, or None for an entry that is skipped (a folder, a file the
    operating system added, a half-written file). Raises for anything that could land outside the
    scan's directory or is not a plain file."""
    name = info.filename
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind == stat.S_IFLNK:
        raise BundleError("unsafe_path", f"“{name}” is a symbolic link; a scan holds only files.")
    if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise BundleError("unsafe_path", f"“{name}” is not a plain file.")
    if "\\" in name or "\x00" in name or name.startswith("/") or re.match(r"[A-Za-z]:", name):
        raise BundleError("unsafe_path", f"“{name}” is not a relative path inside the zip.")
    parts = name.split("/")
    if info.is_dir():
        parts = parts[:-1]
    if any(part in ("", ".", "..") for part in parts):
        raise BundleError("unsafe_path", f"“{name}” points outside the scan.")
    if any(part in IGNORED_PARTS for part in parts) or any(part.startswith(".") for part in parts):
        return None  # .DS_Store, __MACOSX/, half-written `.<name>.tmp`
    if len(parts) > MAX_DEPTH or any(len(part) > 255 or not SAFE_PART.fullmatch(part) for part in parts):
        raise BundleError("unsafe_path", f"“{name}” is not a file name a scan uses.")
    return None if info.is_dir() else parts


def _unwrap(entries: dict[str, zipfile.ZipInfo]) -> dict[str, zipfile.ZipInfo]:
    """A zip of the unpacked folder has one folder at the top: take its contents."""
    if STATUS_FILE in entries or MANIFEST in entries:
        return entries
    tops = {path.split("/")[0] for path in entries}
    if len(tops) == 1 and all("/" in path for path in entries):
        top = tops.pop() + "/"
        return {path.removeprefix(top): info for path, info in entries.items()}
    return entries


def _manifest(zf: zipfile.ZipFile, info: zipfile.ZipInfo | None) -> dict:
    if info is None:
        return {}  # downloaded before bundles had one: version 1
    data = _json(zf, info, MANIFEST, MAX_MANIFEST_BYTES)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise BundleError("not_a_scan", "This zip is not a RoomReset scan: its bundle.json is from something else.")
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise BundleError("invalid_scan_file", "bundle.json has no valid version.")
    if version > VERSION:
        raise BundleError("unsupported_bundle_version", f"This scan was downloaded from a newer RoomReset (bundle version {version}); "
                          f"this server reads version {VERSION}.", "Import it where it was downloaded, or update this server.")
    mode = data.get("mode")
    if mode is not None and mode not in MODES:
        raise BundleError("unsupported_mode", f"This scan was recorded in a mode this server does not know ({str(mode)[:40]}).",
                          "Import it on the server it was downloaded from.")
    source = data.get("scan_id")
    return {"version": version, "mode": mode, "name": clean_name(data.get("name")),
            "source_id": source if isinstance(source, str) and config.ID_PATTERN.fullmatch(source) else None}


def _json(zf: zipfile.ZipFile, info: zipfile.ZipInfo, label: str, limit: int):
    if info.file_size > limit:
        raise BundleError("invalid_scan_file", f"{label} is {info.file_size / 1e6:.0f} MB, too large for what it holds.")
    try:
        return json.loads(_read(zf, info))
    except (ValueError, UnicodeDecodeError):
        raise BundleError("invalid_scan_file", f"{label} is not valid JSON.")


def _read(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        return zf.read(info)
    except Exception as error:  # bad CRC (BadZipFile), cut-off data (EOFError), zlib.error
        raise BundleError("corrupt_bundle", f"“{info.filename}” in the zip is damaged ({error}).",
                          "Download the scan again; the zip may not have finished downloading.")


def _check_layout(bundle: Bundle, claimed_mode: str | None) -> None:
    """What must be there, from the file names alone (and status.json)."""
    names = bundle.members
    bundle.frames = sorted(p.removeprefix("frames/") for p in names if p.startswith("frames/") and FRAME.fullmatch(p.removeprefix("frames/")))
    if STATUS_FILE not in names:
        if not bundle.frames:
            raise BundleError("not_a_scan", "This zip is not a RoomReset scan: it has no status.json and no frames.")
        raise BundleError("bundle_incomplete", "The scan’s status.json is missing from the zip.")

    from .store import ScanState  # store imports this module

    raw = _read(bundle.zf, names[STATUS_FILE])
    if len(raw) > MAX_MANIFEST_BYTES:
        raise BundleError("invalid_scan_file", "status.json is too large for what it holds.")
    try:
        state = ScanState.model_validate_json(raw)
    except ValidationError:
        raise BundleError("invalid_scan_file", "status.json is not a scan status this server reads.")
    if state.status == "collecting":
        raise BundleError("scan_unfinished", "This scan was downloaded while it was still recording, so it has no 3D model.",
                          "Record the room again.")
    if state.status == "processing":
        raise BundleError("scan_unfinished", "This scan was downloaded while its 3D model was still being built.",
                          "Download it again once its 3D model is ready.")
    result = state.result
    if result is None or result.status != state.status or (result.error is None) != (state.status == "ok"):
        raise BundleError("invalid_scan_file", f"status.json says “{state.status}” but holds no matching result.")
    if min(result.num_frames, result.num_registered, result.num_points) < 0 or result.num_registered > result.num_frames:
        raise BundleError("invalid_scan_file", "status.json holds impossible numbers of frames or points.")
    bundle.status = state.status

    if not bundle.frames:
        raise BundleError("bundle_incomplete", "The zip holds no frames (frames/frame_00000.jpg, …).")

    has_xr = any(p.startswith("xr/") for p in names)
    has_live = any(p.startswith("live/") for p in names)
    found: Mode = "AR" if has_xr else "Live" if has_live else "Upload"
    mode = claimed_mode or found
    if has_xr and mode != "AR":
        raise BundleError("invalid_scan_file", f"bundle.json says this is {'an' if mode == 'Upload' else 'a'} {mode} scan, but it holds AR data (xr/).")
    if mode == "AR" and not any(p.startswith("xr/frame_") and p.endswith(".json") for p in names):
        raise BundleError("bundle_incomplete", "This AR scan has no camera poses (xr/frame_*.json).")
    bundle.mode = mode

    max_frames = XrLimits.max_frames if mode == "AR" else FrameLimits.max_frames
    if len(bundle.frames) > max_frames:
        raise BundleError("invalid_scan_file", f"The zip holds {len(bundle.frames)} frames; {'an AR' if mode == 'AR' else 'a'} scan has at most {max_frames}.")
    if len(bundle.frames) < result.num_frames:
        raise BundleError("bundle_incomplete", f"The scan had {result.num_frames} frames, the zip holds {len(bundle.frames)}.")

    if state.status == "ok":
        needed = ["room_model.json", "points.ply"] + (["model_info.json"] if mode == "AR" else [])
        if missing := [n for n in needed if n not in names]:
            raise BundleError("bundle_incomplete", f"The scan’s 3D model is missing from the zip ({', '.join(missing)}).")


# ---------- unpacking ----------


def unpack(bundle: Bundle, target: Path) -> None:
    """Write the checked files into the empty directory `target`, then check what they hold."""
    check_room(target, bundle.unpacked_bytes)
    if bundle.mode == "Live":
        (target / "live").mkdir()  # what marks a scan Live (scan_mode); its files are caches, not taken
    root = target.resolve()
    for path, info in bundle.members.items():
        file = (root / path).resolve()
        if not file.is_relative_to(root):  # cannot happen after _parts; kept as a second lock
            raise BundleError("unsafe_path", f"“{path}” points outside the scan.")
        file.parent.mkdir(parents=True, exist_ok=True)
        _unpack_file(bundle.zf, info, path, file)
    check_files(target, bundle)


def _unpack_file(zf: zipfile.ZipFile, info: zipfile.ZipInfo, path: str, file: Path) -> None:
    magic = JPEG_MAGIC if path.endswith(".jpg") and path.startswith(("frames/", "photos/")) else \
        PNG_MAGIC if path.endswith(".png") and path.startswith("xr/") else None
    written = 0
    try:
        with zf.open(info) as source, open(file, "xb") as out:  # "x": never through an existing file or link
            while chunk := source.read(1024 * 1024):
                if written == 0 and magic and not chunk.startswith(magic):
                    kind = "JPEG" if magic == JPEG_MAGIC else "PNG"
                    raise BundleError("invalid_scan_file", f"“{path}” is not a {kind} image.")
                written += len(chunk)
                if written > info.file_size:  # zipfile stops at the stated size; a second lock
                    raise BundleError("zip_bomb", f"“{path}” unpacks to more than the zip says.", "This is not a scan.")
                out.write(chunk)
    except BundleError:
        raise
    except OSError as error:
        if error.errno == 28:  # ENOSPC
            raise BundleError("server_full", "The server ran out of room while unpacking the scan.", "Try later.", status=507)
        if isinstance(error, (FileExistsError, IsADirectoryError, NotADirectoryError)):
            raise BundleError("unsafe_path", f"“{path}” clashes with another file in the zip.")
        raise BundleError("corrupt_bundle", f"“{path}” in the zip is damaged.", "Download the scan again; the zip may not have finished downloading.")
    except Exception as error:  # bad CRC (BadZipFile), cut-off data (EOFError), zlib.error
        raise BundleError("corrupt_bundle", f"“{path}” in the zip is damaged ({type(error).__name__}).",
                          "Download the scan again; the zip may not have finished downloading.")
    if magic and written == 0:
        raise BundleError("invalid_scan_file", f"“{path}” is empty.")


# ---------- what the unpacked files hold ----------


class _Camera(BaseModel):
    name: str
    position: tuple[float, float, float]
    rotation: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    focal: tuple[float, float]
    principal_point: tuple[float, float]


class _Cameras(BaseModel):
    cameras: list[_Camera]


class _FrameMeta(BaseModel, extra="forbid"):
    """frames/frame_*.json: what Scan.frame() reads (and passes on as keywords, so nothing else)."""

    heading: float | None = None
    tilt: float | None = None
    sharpness: float = 0.0


def check_files(root: Path, bundle: Bundle) -> None:
    """Read every file the API, the viewer or processing reads, as they read it: a bad one would
    break the list of scans (preview/info.json), the viewer or processing again."""
    def load(rel: str, model):
        file = root / rel
        if not file.is_file():
            return None
        if file.stat().st_size > MAX_JSON_BYTES:
            raise BundleError("invalid_scan_file", f"{rel} is too large for what it holds.")
        try:
            return model.model_validate_json(file.read_bytes()) if model else json.loads(file.read_bytes())
        except (ValidationError, ValueError, UnicodeDecodeError) as error:
            detail = f" ({_first_error(error)})" if isinstance(error, ValidationError) else ""
            raise BundleError("invalid_scan_file", f"{rel} is not valid{detail}.")

    for name in bundle.frames:
        load(f"frames/{name[:-4]}.json", _FrameMeta)
    load("room_model.json", RoomModel)
    if (cameras := load("cameras.json", _Cameras)) is not None:
        for camera in cameras.cameras:
            if not PHOTO.fullmatch(camera.name) or not (root / "photos" / camera.name).is_file():
                raise BundleError("bundle_incomplete", f"The photo {camera.name[:80]} named in cameras.json is missing from the zip.")
    if load("preview/info.json", PreviewInfo) is not None and not (root / "preview" / "points.bin").is_file():
        raise BundleError("bundle_incomplete", "The preview of the 3D model is missing from the zip (preview/points.bin).")
    if bundle.mode == "AR":
        _check_xr(root, bundle, load)


def _check_xr(root: Path, bundle: Bundle, load) -> None:
    import numpy as np

    from reconstruction.xr import XrModelInfo
    from reconstruction.xr.capture import _from_json
    from reconstruction.xr.roommap import RoomMap

    load("model_info.json", XrModelInfo)
    load("xr/room_map.json", RoomMap)
    session = load("xr/session.json", None)
    if session is not None and not isinstance(session, dict):
        raise BundleError("invalid_scan_file", "xr/session.json is not valid.")
    frames = set(bundle.frames)
    for file in sorted((root / "xr").glob("frame_*.json")):
        name = file.name.removesuffix(".json") + ".jpg"
        if name not in frames:
            raise BundleError("bundle_incomplete", f"The frame {name} of xr/{file.name} is missing from the zip.")
        data = load(f"xr/{file.name}", None)
        try:
            frame = _from_json(name, data)
            ok = frame.world_from_camera.shape == (3, 4) and np.isfinite(frame.world_from_camera).all() and frame.width > 0 and frame.height > 0
        except (KeyError, TypeError, ValueError, AttributeError):
            ok = False
        if not ok:
            raise BundleError("invalid_scan_file", f"xr/{file.name} is not a valid camera pose.")


def _first_error(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    return f"{where}: {first['msg']}"[:160] if where else first["msg"][:160]
