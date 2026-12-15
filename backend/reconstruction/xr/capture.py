"""Frames recorded with WebXR: the photo plus where the phone was, its lens and (maybe) depth.

The AR mode of New scan (frontend `pages/XrScan.jsx`) tracks the phone with WebXR (ARCore under
Chrome) and uploads only the keyframes it picked, each with its tracked pose and intrinsics, and a
depth map when the phone has the `depth-sensing` feature. With depth it also sends depth-only
frames, whose depth is fused but whose features are not matched: keyframes of blank views (a bare
wall), and frames between the keyframes (about 4 a second while the phone moves, with a 160 px
photo). A frame is stored as
an ordinary frame of the scan (`Scan`), so everything that reads scans works on it, plus what
WebXR knew about it:

    <scan dir>/
        frames/frame_00000.jpg        the photo, as for every scan (scan.py)
        frames/frame_00000.json       heading/tilt/sharpness, as for every scan
        xr/frame_00000.json           XrFrame: pose, lens, time, tracking state (format below)
        xr/frame_00000.depth.png      depth in millimetres (uint16 PNG, 0 = unknown), if the phone had depth
        xr/session.json               what the phone reported at the end (coverage, its own timings)
        xr/room_map.json              the phone's map of the room at the end (roommap.py), if it sent one

xr/frame_00000.json, in the stored photo's pixels (top-left origin, y down):

    {
      "world_from_camera": [[...], [...], [...]],  3 x 4, metres, COLMAP camera axes (x right,
                                                   y down, z forward), WebXR world (+y up)
      "focal": [fx, fy], "principal_point": [cx, cy], "width": w, "height": h,
      "time": 1234.5,                              ms, XRFrame time
      "tracking": true,                            false when WebXR only guessed the position
      "sharpness": 85.2 or null,                   the phone's sharpness score (Laplacian variance of a
                                                   160 px copy, as frameGate.js), if it sent one
      "depth_size": [w, h] or null,                the depth map, same view as the photo
      "depth_only": false,                         true: kept for its depth alone (has depth)
      "between": false                             true: a depth-only frame between keyframes (not a
                                                   blank-wall keyframe)
    }

The phone sends the WebXR pose as it is (`XRView.transform.matrix`, column-major, camera looking
down -z with +y up); `webxr_to_colmap` turns it into COLMAP's camera axes. WebXR's world is
gravity-aligned and in metres, which is what gives the model its real scale.
"""

import json
import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..frames import resize
from ..scan import FrameError, FrameLimits, Scan

XR_DIR = "xr"
SESSION_FILE = "session.json"
ROOM_MAP_FILE = "room_map.json"

_FLIP = np.diag([1.0, -1.0, -1.0])
"""WebXR view axes (x right, y up, looking down -z) to COLMAP camera axes (x right, y down, z forward)."""


@dataclass(frozen=True)
class XrLimits:
    min_short_side: int = 360
    """Lower than for plain scans (480): the pose comes from WebXR, so features only have to match
    between neighbouring frames, and some phones hand out a 640 x 480 camera image."""

    min_depth_only_side: int = 64
    """The same for a depth-only frame (`depth_only` with depth): its photo only colours the fused
    points, so the phone sends the 160 px copy it reads for the sharpness check anyway."""

    max_image_size: int = FrameLimits.max_image_size
    max_frames: int = 2000
    """The phone keeps a keyframe only when it shows something new (at most 800) and sends at most
    1200 depth-only frames (about 4 a second while it moves: 5 minutes), so 2000 is a long scan.
    More than for other scans (`FrameLimits.max_frames`, 900): most of these are small depth-only frames."""

    max_depth_side: int = 320


@dataclass(frozen=True)
class XrFrame:
    name: str
    world_from_camera: np.ndarray
    """3 x 4: rotation (columns: camera right, down, forward in the world) and centre."""
    focal: tuple[float, float]
    principal_point: tuple[float, float]
    width: int
    height: int
    time: float = 0.0
    tracking: bool = True
    depth_size: tuple[int, int] | None = None
    sharpness: float | None = None
    depth_only: bool = False
    """Kept for its depth alone: no features. A view without texture (a blank wall) or a frame
    between keyframes (`between`)."""
    between: bool = False
    """One of the depth-only frames the phone sends between keyframes (always `depth_only`), so
    they can be left out on their own (`XrOptions.use_depth_frames`)."""

    @property
    def rotation(self) -> np.ndarray:
        return self.world_from_camera[:, :3]

    @property
    def centre(self) -> np.ndarray:
        return self.world_from_camera[:, 3]

    @property
    def K(self) -> np.ndarray:
        (fx, fy), (cx, cy) = self.focal, self.principal_point
        return np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])


def webxr_to_colmap(matrix: list[float]) -> np.ndarray:
    """`XRView.transform.matrix` (16 numbers, column-major, world from view) as a 3 x 4
    world-from-camera matrix in COLMAP camera axes."""
    m = np.asarray(matrix, dtype=np.float64).reshape(4, 4).T  # column-major → rows
    return np.c_[m[:3, :3] @ _FLIP, m[:3, 3]]


def colmap_to_webxr(world_from_camera: np.ndarray) -> list[float]:
    """The inverse of `webxr_to_colmap`, for simulations and tests."""
    m = np.eye(4)
    m[:3, :3] = world_from_camera[:, :3] @ _FLIP
    m[:3, 3] = world_from_camera[:, 3]
    return m.T.ravel().tolist()


class XrScan:
    """The WebXR side of a scan directory. The photos themselves live in `Scan`."""

    def __init__(self, root: Path):
        self.scan = Scan(root)
        self.root = Path(root)

    @property
    def xr_dir(self) -> Path:
        return self.root / XR_DIR

    def is_xr(self) -> bool:
        return self.xr_dir.is_dir()

    def start(self) -> None:
        self.xr_dir.mkdir(parents=True, exist_ok=True)

    def add_frame(self, jpeg: bytes, meta: dict, depth: bytes | None = None, limits: XrLimits = XrLimits()) -> XrFrame:
        """Check and store one keyframe from the phone. `meta` is the JSON the phone sent:
        `pose` (16 numbers, `XRView.transform.matrix`), `intrinsics` ({fx, fy, cx, cy} in pixels of
        this image), optional `time`, `tracking`, `sharpness` and, with `depth`, `depth_size` [w, h],
        `depth_scale` (metres per unit, default 0.001), `depth_only` and `between` (both ignored without
        depth). `depth` is uint16 little-endian, row by row from the top-left, aligned with the photo.

        Raises `FrameError` like `Scan.add_frame`.
        """
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise FrameError("unreadable_frame", "The frame could not be read as an image.", "Send JPEG or PNG images.")
        height, width = image.shape[:2]
        depth_only = bool(meta.get("depth_only", False)) and depth is not None
        min_side = limits.min_depth_only_side if depth_only else limits.min_short_side
        if min(width, height) < min_side:
            raise FrameError("frame_too_small", f"The frame is {width}x{height}.", f"Use at least {min_side}p.")
        if len(self.scan.frame_names()) >= limits.max_frames:
            raise FrameError("scan_full", f"The scan already has {limits.max_frames} frames.", "Finish the scan now.")
        world_from_camera, K = _check_meta(meta)
        depth_map = _decode_depth(depth, meta, limits) if depth is not None else None

        stored = resize(image, limits.max_image_size)
        sx, sy = stored.shape[1] / width, stored.shape[0] / height
        self.start()
        frame = self.scan._add_image(stored, {}, FrameLimits(max_image_size=limits.max_image_size))  # same files as Scan.add_frame
        xr = XrFrame(
            name=frame.name,
            world_from_camera=world_from_camera,
            focal=(K[0, 0] * sx, K[1, 1] * sy),
            principal_point=(K[0, 2] * sx, K[1, 2] * sy),
            width=stored.shape[1],
            height=stored.shape[0],
            time=float(meta.get("time") or 0.0),
            tracking=bool(meta.get("tracking", True)),
            depth_size=None if depth_map is None else (depth_map.shape[1], depth_map.shape[0]),
            sharpness=_number_or_none(meta.get("sharpness")),
            depth_only=depth_only,
            between=depth_only and bool(meta.get("between", False)),
        )
        if depth_map is not None:
            cv2.imwrite(str(self.depth_path(frame.name)), depth_map)
        self._meta_path(frame.name).write_text(json.dumps(_to_json(xr)))
        return xr

    def frames(self) -> list[XrFrame]:
        """Stored keyframes that have a pose, in arrival order."""
        frames = []
        for name in self.scan.frame_names():
            path = self._meta_path(name)
            if path.is_file():
                frames.append(_from_json(name, json.loads(path.read_text())))
        return frames

    def depth_path(self, name: str) -> Path:
        return self.xr_dir / Path(name).with_suffix(".depth.png").name

    def load_depth(self, frame: XrFrame) -> np.ndarray | None:
        """Depth in metres (float32, 0 = unknown), or None if the phone sent none for this frame."""
        if frame.depth_size is None:
            return None
        mm = cv2.imread(str(self.depth_path(frame.name)), cv2.IMREAD_UNCHANGED)
        return None if mm is None else mm.astype(np.float32) / 1000.0

    def save_session(self, report: dict) -> None:
        self.start()
        (self.xr_dir / SESSION_FILE).write_text(json.dumps(report))

    def load_session(self) -> dict | None:
        path = self.xr_dir / SESSION_FILE
        return json.loads(path.read_text()) if path.is_file() else None

    @property
    def room_map_path(self) -> Path:
        return self.xr_dir / ROOM_MAP_FILE

    def _meta_path(self, name: str) -> Path:
        return self.xr_dir / Path(name).with_suffix(".json").name


def _check_meta(meta: dict) -> tuple[np.ndarray, np.ndarray]:
    """The pose and the intrinsics matrix from the phone's JSON; `FrameError` if they make no sense."""
    def invalid(what: str) -> FrameError:
        return FrameError("invalid_metadata", f"The frame's {what} is missing or not a number.", "Send the WebXR view pose and intrinsics with every frame.")

    pose = meta.get("pose")
    if not isinstance(pose, list) or len(pose) != 16 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in pose):
        raise invalid("pose")
    world_from_camera = webxr_to_colmap(pose)
    rotation = world_from_camera[:, :3]
    if abs(np.linalg.det(rotation) - 1) > 1e-2 or np.abs(rotation.T @ rotation - np.eye(3)).max() > 1e-2:
        raise invalid("pose rotation")
    intrinsics = meta.get("intrinsics") or {}
    values = [intrinsics.get(k) for k in ("fx", "fy", "cx", "cy")]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values) or values[0] <= 0 or values[1] <= 0:
        raise invalid("intrinsics")
    fx, fy, cx, cy = values
    return world_from_camera, np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])


def _decode_depth(data: bytes, meta: dict, limits: XrLimits) -> np.ndarray:
    """The phone's raw depth as uint16 millimetres, as stored."""
    size = meta.get("depth_size")
    if not (isinstance(size, list) and len(size) == 2 and all(isinstance(v, int) and 0 < v <= limits.max_depth_side for v in size)):
        raise FrameError("invalid_metadata", "The depth map's size is missing or too large.", f"Send depth_size [w, h], at most {limits.max_depth_side} a side.")
    width, height = size
    if len(data) != 2 * width * height:
        raise FrameError("invalid_metadata", "The depth map does not match its size.", "Send uint16 values, row by row.")
    raw = np.frombuffer(data, "<u2").reshape(height, width).astype(np.float64)
    metres = raw * float(meta.get("depth_scale") or 0.001)
    return np.clip(np.round(metres * 1000), 0, 65535).astype(np.uint16)


def _number_or_none(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _to_json(frame: XrFrame) -> dict:
    return {
        "world_from_camera": np.round(frame.world_from_camera, 7).tolist(),
        "focal": [round(v, 3) for v in frame.focal],
        "principal_point": [round(v, 3) for v in frame.principal_point],
        "width": frame.width,
        "height": frame.height,
        "time": frame.time,
        "tracking": frame.tracking,
        "depth_size": list(frame.depth_size) if frame.depth_size else None,
        "sharpness": None if frame.sharpness is None else round(frame.sharpness, 2),
        "depth_only": frame.depth_only,
        "between": frame.between,
    }


def _from_json(name: str, data: dict) -> XrFrame:
    return XrFrame(
        name=name,
        world_from_camera=np.array(data["world_from_camera"], dtype=np.float64),
        focal=tuple(data["focal"]),
        principal_point=tuple(data["principal_point"]),
        width=data["width"],
        height=data["height"],
        time=data.get("time", 0.0),
        tracking=data.get("tracking", True),
        depth_size=tuple(data["depth_size"]) if data.get("depth_size") else None,
        sharpness=data.get("sharpness"),
        depth_only=data.get("depth_only", False),
        between=data.get("between", False),
    )
