"""Reconstruction adapter: what Stage 1 left in a scan directory, read into one `ScanInput`.

Only reads. Everything the twin derives goes under `<scan>/twin/` (see pipeline.py); the
reconstruction's own files are never written.

What a processed scan directory holds (reconstruction/scan.py, photos.py, xr/):

| File | What | Always? |
|------|------|---------|
| points.ply | sparse points: xyz, normal, rgb (binary little-endian) | yes |
| cameras.json + photos/ | every placed frame: centre, camera→model rotation (columns: right, down, forward), pinhole lens in photo pixels; the frame as a ≤640 px JPEG | yes |
| model_info.json | WebXR scan: the model is in metres, +y along gravity | AR scans only |
| xr/frame_*.depth.png | phone depth, uint16 millimetres, same view as the photo | AR scans whose phone had depth |

All in one frame: room_model.json's coordinates, +y up. Classic (COLMAP) scans have an arbitrary
scale; AR scans are in metres.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from .errors import TwinError
from .geometry import Camera

PIPELINE_CLASSIC = "classic"
PIPELINE_WEBXR = "webxr"


@dataclass
class View:
    """One photo and its camera. `depth()` is the phone's metric depth if it sent one, else None."""

    name: str
    camera: Camera
    image: Callable[[], np.ndarray | None]
    depth: Callable[[], np.ndarray | None] = lambda: None


@dataclass
class ScanInput:
    scan_id: str
    root: Path
    pipeline: Literal["classic", "webxr"]
    xyz: np.ndarray
    """(N, 3) float64 sparse points."""
    rgb: np.ndarray
    """(N, 3) uint8."""
    normals: np.ndarray | None
    views: list[View]
    fingerprint: str = ""
    """Changes when any input file changes: cache key for derived artifacts."""
    notes: list[str] = field(default_factory=list)
    """What was missing or skipped, for the scene's provenance (nothing is dropped silently)."""

    @property
    def metric(self) -> bool:
        return self.pipeline == PIPELINE_WEBXR


def load_scan(root: Path, scan_id: str | None = None) -> ScanInput:
    """Read a processed scan. Raises TwinError if what every scan must have is missing."""
    root = Path(root)
    scan_id = scan_id or root.name
    ply = root / "points.ply"
    cameras = root / "cameras.json"
    if not ply.is_file():
        raise TwinError("scan_not_processed", f"Scan {scan_id} has no points.ply.", "Process the scan first.")
    if not cameras.is_file():
        raise TwinError("scan_without_cameras", f"Scan {scan_id} has no cameras.json.", "Process the scan again with the current pipeline.")

    vertex = read_ply(ply)
    xyz = np.column_stack([vertex[k] for k in "xyz"]).astype(np.float64)
    rgb = np.column_stack([vertex[k] for k in ("red", "green", "blue")]).astype(np.uint8)
    normals = np.column_stack([vertex[k] for k in ("nx", "ny", "nz")]).astype(np.float64) if "nx" in vertex.dtype.names else None
    if len(xyz) < 50 or not np.isfinite(xyz).all():
        raise TwinError("too_few_points", f"Scan {scan_id} has {len(xyz)} usable points.", "Record the room again, slower and from more places.")

    pipeline = PIPELINE_WEBXR if (root / "model_info.json").is_file() else PIPELINE_CLASSIC
    notes = []
    views = _views(root, json.loads(cameras.read_text())["cameras"], pipeline, notes)
    if not views:
        raise TwinError("no_photos", f"Scan {scan_id} has no placed photos.", "Process the scan again with the current pipeline.")

    scan = ScanInput(scan_id, root, pipeline, xyz, rgb, normals, views, notes=notes)
    scan.fingerprint = _fingerprint([ply, cameras, root / "model_info.json"])
    return scan


def _views(root: Path, cameras: list[dict], pipeline: str, notes: list[str]) -> list[View]:
    views = []
    missing = 0
    for entry in cameras:
        photo = root / "photos" / entry["name"]
        if not photo.is_file():
            missing += 1
            continue
        camera = Camera(
            centre=np.asarray(entry["position"], float),
            rotation=np.asarray(entry["rotation"], float),
            focal=np.asarray(entry["focal"], float),
            principal_point=np.asarray(entry["principal_point"], float),
            size=(int(entry["width"]), int(entry["height"])),
        )
        depth = None
        if pipeline == PIPELINE_WEBXR:
            depth_file = root / "xr" / f"{Path(entry['name']).stem}.depth.png"
            if depth_file.is_file():
                depth = lambda f=depth_file, size=camera.size: _phone_depth(f, size)
        views.append(View(entry["name"], camera, lambda p=photo: cv2.imread(str(p), cv2.IMREAD_COLOR), depth or (lambda: None)))
    if missing:
        notes.append(f"{missing} cameras without a photo were skipped")
    return views


def _phone_depth(path: Path, size: tuple[int, int]) -> np.ndarray | None:
    """Phone depth in metres at the photo's size (0 = unknown)."""
    raw = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if raw is None:
        return None
    return cv2.resize(raw.astype(np.float32) / 1000.0, size, interpolation=cv2.INTER_NEAREST)


def read_ply(path: Path) -> np.ndarray:
    """Vertices (structured array) of a binary little-endian point PLY as written by
    reconstruction (points.ply)."""
    data = Path(path).read_bytes()
    end = data.index(b"end_header\n") + len(b"end_header\n")
    header = data[:end].decode("ascii").splitlines()
    if "format binary_little_endian 1.0" not in header:
        raise TwinError("unreadable_model", f"{path.name} is not a binary little-endian PLY.", "Process the scan again.")
    types = {"float": "<f4", "double": "<f8", "uchar": "u1", "int": "<i4", "uint": "<u4"}
    elements, current = [], None
    for line in header:
        parts = line.split()
        if parts[0] == "element":
            current = {"name": parts[1], "count": int(parts[2]), "props": []}
            elements.append(current)
        elif parts[0] == "property" and current is not None:
            current["props"].append(parts[1:])
    if not elements or elements[0]["name"] != "vertex":
        raise TwinError("unreadable_model", f"{path.name} has no vertices.", "Process the scan again.")
    element = elements[0]
    dtype = np.dtype([(p[1], types[p[0]]) for p in element["props"]])
    return np.frombuffer(data, dtype, element["count"], end)


def _fingerprint(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        if path.is_file():
            stat = path.stat()
            digest.update(f"{path.name}:{stat.st_size}:{stat.st_mtime_ns};".encode())
    return digest.hexdigest()[:16]
