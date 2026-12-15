"""Previews of a scan's model while it is being built, so a viewer can fill in step by step.

`reconstruct_scan` publishes a preview whenever the model gets better:

1. the live service's rough model, if the scan was recorded live (right away),
2. in every calibration pass, after each step of COLMAP's global mapper: cameras placed (about
   half-way through a pass, every frame is in it already), bundle adjustment, points added,
3. the finished model.

Each preview replaces the last one in `<scan>/preview/points.bin` (format below), described by
`<scan>/preview/info.json` (`PreviewInfo`). Both are written atomically, the points first, so a
version announced in info.json is always on disk. The points file may already be newer than the
info a client saw: it carries its own version.

points.bin, little-endian:

    offset 0   4 bytes   b"LPV1"
           4   uint32    version
           8   uint32    N, number of points
          12   uint32    M, number of cameras
          16   float32   N x 3  point positions
               float32   M x 3  camera centres, in frame order
               uint8     N x 3  point colours (RGB)
               int8      N x 3  point normals x 127 (optional: only the final preview has them)

Colours: COLMAP colours the points only once mapping is done, so every preview but the live and
the final one has all colours 0 (black). Viewers should shade those themselves, by height say.

The final preview holds exactly the points of `room_model.json`, in the same order, with the
colours taken from the frames and a normal per point (see `pointcloud.extract_cloud`). That is
how the viewer gets colours and normals for the finished model: it pairs them with the model's
points by index (only in the preview frame below, so normals must be turned with the points).
Files without normals end after the colours; readers check the length.

Coordinates: +y up, like the final model. Every mapping pass starts in a new arbitrary frame, so
each preview is turned and scaled onto the previous one (a fit on the camera centres of the frames
both share, rotating about the vertical only). The previews of one run therefore line up and a
viewer can swap them in place. The final model is upright and centred on its own, so it differs
from the preview frame by a turn about the vertical, a scale and a shift.
"""

import logging
import os
import struct
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pycolmap

from models import PreviewInfo, ProcessingProgress

from .pointcloud import Cloud, PointCloudOptions, extract_points, upright_transform
from .scan import Scan

log = logging.getLogger(__name__)

MAGIC = b"LPV1"
_HEADER = struct.Struct("<4sIII")

POINTS_FILE = "points.bin"
INFO_FILE = "info.json"

MIN_SHARED_FRAMES = 3
"""Fewer frames in common with the last preview: start a new frame instead of fitting (the view jumps once)."""

SPARSER = 0.5
"""A preview with fewer than this share of the shown one's points is skipped (until the final one)."""


@dataclass(frozen=True)
class Preview:
    version: int
    points: np.ndarray
    """N x 3 float32"""
    colors: np.ndarray
    """N x 3 uint8"""
    cameras: np.ndarray
    """M x 3 float32"""
    normals: np.ndarray | None = None
    """N x 3 float32 unit vectors, or None"""


def preview_dir(scan: Scan) -> Path:
    return scan.root / "preview"


def preview_file(scan: Scan) -> Path:
    return preview_dir(scan) / POINTS_FILE


def load_preview_info(scan: Scan) -> PreviewInfo | None:
    file = preview_dir(scan) / INFO_FILE
    try:
        return PreviewInfo.model_validate_json(file.read_text())
    except FileNotFoundError:
        return None


def encode_preview(preview: Preview) -> bytes:
    points = np.ascontiguousarray(preview.points, dtype="<f4").reshape(-1, 3)
    colors = np.ascontiguousarray(preview.colors, dtype=np.uint8).reshape(-1, 3)
    cameras = np.ascontiguousarray(preview.cameras, dtype="<f4").reshape(-1, 3)
    header = _HEADER.pack(MAGIC, preview.version, len(points), len(cameras))
    data = header + points.tobytes() + cameras.tobytes() + colors.tobytes()
    if preview.normals is not None:
        normals = np.asarray(preview.normals, dtype=np.float32).reshape(-1, 3)
        data += np.clip(np.round(normals * 127), -127, 127).astype(np.int8).tobytes()
    return data


def decode_preview(data: bytes) -> Preview:
    magic, version, n, m = _HEADER.unpack_from(data)
    if magic != MAGIC:
        raise ValueError("not a preview file")
    offset = _HEADER.size
    points = np.frombuffer(data, "<f4", n * 3, offset).reshape(n, 3)
    offset += 12 * n
    cameras = np.frombuffer(data, "<f4", m * 3, offset).reshape(m, 3)
    offset += 12 * m
    colors = np.frombuffer(data, np.uint8, n * 3, offset).reshape(n, 3)
    offset += 3 * n
    normals = None
    if len(data) >= offset + 3 * n and n:
        normals = np.frombuffer(data, np.int8, n * 3, offset).reshape(n, 3).astype(np.float32) / 127
    return Preview(version=version, points=points, colors=colors, cameras=cameras, normals=normals)


def yaw_similarity(src: np.ndarray, dst: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Scale s, rotation R about +y and shift t minimising |dst - (s R src + t)|, for upright point sets."""
    mu_s, mu_d = src.mean(axis=0), dst.mean(axis=0)
    a, b = src - mu_s, dst - mu_d
    # Rotation about y maps (x, z) to (c x + s z, -s x + c z); choose the angle that best maps a onto b.
    sin = np.sum(a[:, 0] * b[:, 2] - a[:, 2] * b[:, 0])
    cos = np.sum(a[:, 0] * b[:, 0] + a[:, 2] * b[:, 2])
    angle = np.arctan2(sin, cos)
    c, s = np.cos(angle), np.sin(angle)
    rotation = np.array([[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]])
    spread = np.sum(a * a)
    scale = float(np.sum(b * (a @ rotation.T)) / spread) if spread > 1e-12 else 1.0
    return scale, rotation, mu_d - scale * rotation @ mu_s


class Progress:
    """Tells the caller of `reconstruct_scan` where it is, publishes previews of the model, and
    times every stage.

    `on_progress` gets a `ProcessingProgress` at every step; the API stores it in the scan's
    status. Without it, nothing is reported or written, but stages are still timed: `timings`
    holds the seconds spent per stage (`features`, `matching`, `lens`, `mapping`, `finishing`).
    Never raises: a broken preview must not break reconstruction (the mapper calls `model` from
    C++, where a Python exception would abort it).
    """

    def __init__(self, scan: Scan, on_progress: Callable[[ProcessingProgress], None] | None, max_points: int = 30_000):
        self.scan = scan
        self.on_progress = on_progress
        self.points = PointCloudOptions(max_points=max_points)
        self.preview: PreviewInfo | None = None
        self._version = (load_preview_info(scan) or PreviewInfo(version=0, source="live")).version
        self._centres: dict[str, np.ndarray] | None = None
        """Camera centres of the last preview, in preview coordinates: what the next one is fitted to."""
        self._last: ProcessingProgress | None = None
        self.timings: dict[str, float] = {}
        self.mapping_passes = 0
        """Full mapping passes the run needed (set by `run_sfm`)."""
        self._timing: tuple[str, float] | None = None

    def stage(self, stage: str, message: str, done: int = 0, total: int = 0, timer: str | None = None) -> None:
        """Report `stage`. Time is counted towards `timer` (default: the stage) until the next call."""
        self._time(timer or stage)
        if self.on_progress is None:
            return
        self._report(ProcessingProgress(stage=stage, message=message, done=done, total=total, preview=self.preview))

    def finish(self) -> dict[str, float]:
        """Stop the clock; the seconds per stage, rounded."""
        self._time(None)
        return {key: round(seconds, 1) for key, seconds in self.timings.items()}

    def _time(self, key: str | None) -> None:
        now = time.monotonic()
        if self._timing is not None:
            last, started = self._timing
            self.timings[last] = self.timings.get(last, 0.0) + now - started
        self._timing = (key, now) if key else None

    def model(self, reconstruction: pycolmap.Reconstruction, source: str, calibration_pass: int = 0, message: str | None = None,
              cloud: Cloud | None = None, points: tuple[np.ndarray, np.ndarray] | None = None) -> None:
        """Publish `reconstruction` as the next preview; then report `message` (if given) in the current stage.
        With `cloud` (the finished model), the preview holds those points and normals instead of its own;
        with `points` (xyz, rgb in the same coordinates), those points (an AR scan's phone depth, before
        COLMAP has points of its own)."""
        if self.on_progress is None:
            return
        try:
            self.preview = self._publish(reconstruction, source, calibration_pass, cloud, points)
        except Exception:
            log.exception("could not write a preview of %s", self.scan.root)
        if self._last is not None:
            update = {"preview": self.preview} | ({"message": message} if message else {})
            self._report(self._last.model_copy(update=update))

    def live_model(self) -> None:
        """Publish the live service's last rough model, if there is one."""
        if self.on_progress is None:
            return
        model = self.scan.load_live_model()
        if model is not None and model.num_reg_images() >= MIN_SHARED_FRAMES:
            self.model(model, "live")

    def _report(self, progress: ProcessingProgress) -> None:
        self._last = progress
        try:
            self.on_progress(progress)
        except Exception:
            log.exception("progress callback failed")

    def _publish(self, reconstruction: pycolmap.Reconstruction, source: str, calibration_pass: int, cloud: Cloud | None,
                 points: tuple[np.ndarray, np.ndarray] | None = None) -> PreviewInfo | None:
        upright = upright_transform(reconstruction).matrix()
        centres = {
            image.name: upright[:, :3] @ image.projection_center() + upright[:, 3]
            for image in reconstruction.images.values()
            if image.has_pose
        }
        if not centres:
            return self.preview
        if points is not None:
            xyz, rgb = points
            normals = None
        elif cloud is None:
            xyz, rgb = extract_points(reconstruction, self.points)
            normals = None
        else:
            xyz, rgb, normals = cloud.xyz, cloud.rgb, cloud.normals @ upright[:, :3].T
        xyz = xyz @ upright[:, :3].T + upright[:, 3]

        shared = sorted(set(centres) & set(self._centres or {}))
        if len(shared) >= MIN_SHARED_FRAMES:
            scale, rotation, shift = yaw_similarity(np.array([centres[n] for n in shared]), np.array([self._centres[n] for n in shared]))
            if 0.01 < scale < 100:
                xyz = scale * xyz @ rotation.T + shift
                normals = None if normals is None else normals @ rotation.T
                centres = {n: scale * rotation @ c + shift for n, c in centres.items()}
        self._centres = centres
        if source != "final" and self.preview is not None and len(xyz) < SPARSER * self.preview.num_points:
            # Do not swap the view for a much sparser one (an AR scan's phone depth has more points than
            # the first triangulation); later previews are still fitted onto these cameras.
            return self.preview

        self._version += 1
        names = sorted(centres)
        preview = Preview(self._version, xyz.astype(np.float32), rgb, np.array([centres[n] for n in names], dtype=np.float32), normals)
        info = PreviewInfo(
            version=self._version,
            source=source,
            calibration_pass=calibration_pass,
            num_frames=len(centres),
            num_points=len(xyz),
        )
        directory = preview_dir(self.scan)
        directory.mkdir(exist_ok=True)
        _write_atomic(directory / POINTS_FILE, encode_preview(preview))
        _write_atomic(directory / INFO_FILE, info.model_dump_json().encode())
        return info


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
