"""A scan on disk: the frames the phone sent, and what reconstruction writes next to them.

Frames arrive one at a time, in a live session (`live/`) or over `POST /api/scans/{id}/frames`.
Both go through `Scan.add_frame`, so a scan looks the same on disk whichever way it was recorded. The API decides where scans live and picks the (random) ids.

    <scan dir>/
        frames/frame_00000.jpg   frames in arrival order, downscaled to FrameLimits.max_image_size
        frames/frame_00000.json  heading/tilt sent by the phone and the frame's sharpness
        database.db              COLMAP features and matches of processing (reused when processing again)
        live/                    scratch space of the live service: live.db (its own, smaller
                                 features) and the rough sparse models
        sparse/, model/          COLMAP models of the last processing run (model/ is the upright one)
        points.ply               coloured point cloud, with normals
        room_model.json          the RoomModel served by GET /api/scans/{id}/model
        cameras.json, photos/    where each frame was taken, and the frames as small photos (photos.py)
        preview/                 the newest preview of the model (preview.py)
"""

import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pycolmap

from models import RoomModel, ScanError

from .frames import frame_name, resize, sharpness

log = logging.getLogger(__name__)


class FrameError(ValueError):
    """A frame was rejected at upload. The scan itself is fine and keeps collecting."""

    def __init__(self, code: str, message: str, hint: str):
        super().__init__(f"{message} {hint}")
        self.error = ScanError(code=code, message=message, hint=hint)


@dataclass(frozen=True)
class FrameLimits:
    min_short_side: int = 360
    """Pixels on the shorter image side. SIFT needs detail (video.VideoRules.min_short_side)."""

    max_image_size: int = 1280
    """Longest side in pixels. Larger frames are downscaled before they are stored."""

    max_frames: int = 900
    """Per scan: 5 minutes of video split at 3 frames per second. Processing maps at most
    `SfmOptions.max_mapped_frames` of them (the sharpest of each stretch), so more frames cost
    upload time and disk space, not COLMAP time."""


@dataclass(frozen=True)
class Frame:
    name: str
    heading: float | None = None
    """Compass heading of the phone in degrees, if the phone sent it."""
    tilt: float | None = None
    """Tilt of the phone in degrees, if the phone sent it. TODO: agree the exact convention with the frontend."""
    sharpness: float = 0.0
    """Variance of the Laplacian, see `frames.sharpness`. Only comparable between frames of one scan."""


class Scan:
    def __init__(self, root: Path):
        self.root = Path(root)

    @property
    def frames_dir(self) -> Path:
        return self.root / "frames"

    @property
    def database(self) -> Path:
        return self.root / "database.db"

    @property
    def live_dir(self) -> Path:
        return self.root / "live"

    @property
    def live_database(self) -> Path:
        """The live service's COLMAP database: features on 640 px frames, which processing does not use."""
        return self.live_dir / "live.db"

    @property
    def model_dir(self) -> Path:
        return self.root / "model"

    @property
    def points_path(self) -> Path:
        return self.root / "points.ply"

    @property
    def room_model_path(self) -> Path:
        return self.root / "room_model.json"

    @property
    def cameras_path(self) -> Path:
        return self.root / "cameras.json"

    @property
    def photos_dir(self) -> Path:
        return self.root / "photos"

    def frame_names(self) -> list[str]:
        """Stored frames in arrival order."""
        return sorted(p.name for p in self.frames_dir.glob("frame_*.jpg"))

    def frames(self) -> list[Frame]:
        return [self.frame(name) for name in self.frame_names()]

    def frame(self, name: str) -> Frame:
        """One stored frame with what the phone sent about it."""
        meta = self.frames_dir / Path(name).with_suffix(".json")
        fields = json.loads(meta.read_text()) if meta.is_file() else {}
        return Frame(name=name, **fields)

    def add_frame(self, data: bytes, heading: float | None = None, tilt: float | None = None,
                  limits: FrameLimits = FrameLimits()) -> Frame:
        """Check one encoded image (JPEG, PNG, ...) and store it as the next frame.

        Raises `FrameError` if the image cannot be used or the scan is full. Safe to call from
        several threads or processes: a frame never overwrites another one.
        """
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise FrameError("unreadable_frame", "The frame could not be read as an image.", "Send JPEG or PNG images.")
        height, width = image.shape[:2]
        if min(width, height) < limits.min_short_side:
            raise FrameError(
                "frame_too_small",
                f"The frame is {width}x{height}.",
                f"Use at least {limits.min_short_side}p (720p or 1080p is best).",
            )
        for label, value in (("heading", heading), ("tilt", tilt)):
            if value is not None and not math.isfinite(value):
                raise FrameError("invalid_metadata", f"The {label} is not a number.", "Leave it out if the phone has no value.")
        if len(self.frame_names()) >= limits.max_frames:
            raise FrameError(
                "scan_full",
                f"The scan already has {limits.max_frames} frames.",
                "Process the scan now, or send frames less often.",
            )

        return self._add_image(image, {"heading": heading, "tilt": tilt}, limits)

    def add_video(self, video_path: Path, limits: FrameLimits = FrameLimits(), rules=None,
                  on_progress=None) -> list[Frame]:
        """Split a video into frames of this scan (video.py: as many frames as its length calls
        for, the sharpest of each stretch), at most what still fits into `limits.max_frames`.

        The browser splits the same way when it can decode the video, so a scan looks the same on
        disk either way; processing then picks the frames it maps. Raises
        `VideoRequirementError` if the video cannot be used. Blocks while it decodes the whole
        video: call it from a worker. `on_progress(done, total)` after every stored frame.
        """
        from . import video

        rules = rules or video.RULES
        video.check(video.probe(video_path), rules)
        before = len(self.frame_names())
        video.split_video(video_path, lambda image: self._add_image(image, {}, limits), limits.max_frames - before, rules, on_progress)
        return self.frames()[before:]

    def _add_image(self, image: np.ndarray, meta: dict, limits: FrameLimits) -> Frame:
        image = resize(image, limits.max_image_size)
        ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        assert ok
        score = sharpness(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        return self._store(jpeg.tobytes(), {"heading": None, "tilt": None, **meta, "sharpness": score})

    def _store(self, jpeg: bytes, meta: dict) -> Frame:
        """Write the frame under the next free name. Linking the finished file into place claims the
        name atomically, so readers never see a half-written frame and two writers never collide.
        The metadata is written right after; `frames()` treats a missing one as "no metadata"."""
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.frames_dir, prefix=".incoming-", delete=False) as tmp:
            tmp.write(jpeg)
        try:
            index = len(self.frame_names())
            while True:
                name = frame_name(index)
                try:
                    os.link(tmp.name, self.frames_dir / name)
                    break
                except FileExistsError:
                    index += 1
        finally:
            os.unlink(tmp.name)
        (self.frames_dir / Path(name).with_suffix(".json")).write_text(json.dumps(meta))
        return Frame(name=name, **meta)

    def load_live_model(self) -> pycolmap.Reconstruction | None:
        """The live service's last rough model (the largest, if it split), or None. Not upright."""
        try:
            models = [pycolmap.Reconstruction(d) for d in sorted((self.live_dir / "sparse").glob("[0-9]*")) if d.is_dir()]
        except Exception:  # half-written or from another COLMAP version: there just is no live model
            log.exception("could not read the live model of %s", self.root)
            return None
        return max(models, key=lambda m: m.num_reg_images(), default=None)

    def load_model(self) -> RoomModel:
        """The model of the last successful processing run."""
        return RoomModel.model_validate_json(self.room_model_path.read_text())
