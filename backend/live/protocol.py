"""Messages of a live scan session, over HTTP (`/live/http/scans/{scan_id}/...`, see app.py).

Client -> server
    POST .../frames, body: one frame, [4-byte big-endian header length][UTF-8 JSON FrameHeader][image bytes].
            One body per frame, so the metadata can never get out of step with the image.
    POST .../finish: the user is done. The answer ends with `finished` and the session closes.

Server -> client, JSON, in the `messages` list of every answer
    ready     once, after POST .../start
    frame     for every frame: stored or rejected (with the reason)
    progress  after each analysis step, every few seconds: coverage, hints, complete
    structure after each rebuild of the rough sparse model: a sample of its points and the camera
              path, for the structure overlay on the phone
    pose      after each analysis step that placed the newest frame in the rough model: where the
              phone is now, so the overlay follows the camera between rebuilds
    finished  answer to `finish`. The client then calls POST /api/scans/{id}/process.
    error     the session cannot go on.

TODO: still a draft, to be agreed with the frontend.
"""

import json
import struct
from typing import Literal

from pydantic import BaseModel, ValidationError

from models import ScanError


class FrameHeader(BaseModel):
    heading: float | None = None
    """Compass heading of the phone in degrees, if available."""
    tilt: float | None = None
    """Tilt of the phone in degrees, if available."""
    captured_at: float | None = None
    """Client timestamp in ms. Echoed in the `frame` answer so the client can measure latency."""


class Ready(BaseModel):
    type: Literal["ready"] = "ready"
    scan_id: str
    frames: int
    """Frames the scan already has, for example when reconnecting."""


class FrameAck(BaseModel):
    type: Literal["frame"] = "frame"
    accepted: bool
    name: str | None = None
    error: ScanError | None = None
    captured_at: float | None = None


class Hint(BaseModel):
    """Something the user should do now. The frontend shows `message`, or its own text for `code`."""

    code: str
    message: str


class Progress(BaseModel):
    type: Literal["progress"] = "progress"
    frames: int
    registered: int | None = None
    """Frames placed in the rough sparse model. None until the first model is built."""
    points: int = 0
    """3D points in the rough sparse model."""
    coverage: list[bool]
    """Which viewing directions are filmed, in equal bins around the vertical axis, starting at
    `coverage_source`'s zero (north for `heading`, the first frame for `model`)."""
    coverage_source: Literal["heading", "model", "none"]
    complete: bool
    """The scan looks good enough to process. A guide, not a guarantee."""
    hints: list[Hint] = []


class CameraPose(BaseModel):
    """Where one frame was taken. COLMAP's camera convention: x right, y down, z forward."""

    name: str
    cam_from_world: list[list[float]]
    """3 x 4 [R | t]: p_camera = R @ p_world + t."""
    width: int
    height: int
    """Of the stored frame; the intrinsics below are in its pixels."""
    fx: float
    fy: float
    cx: float
    cy: float


class Structure(BaseModel):
    """The rough model, in its upright frame (+y up, arbitrary units, origin at the median point).
    The frame changes between rebuilds: replace the previous structure, do not merge them."""

    type: Literal["structure"] = "structure"
    version: int
    """Counts rebuilds. A `pose` belongs to the structure with the same version."""
    frames: int
    """Frames in the database when the model was built."""
    points: list[tuple[float, float, float]]
    """A sample of the model's points."""
    colors: list[tuple[int, int, int]]
    """RGB of each point."""
    cameras: list[tuple[float, float, float]]
    """Centres of the placed frames, in recording order."""
    latest: CameraPose | None = None
    """The most recent frame in the model, as a starting viewpoint until the first `pose`."""


class Pose(BaseModel):
    """Where the newest placed frame was taken, in the frame of structure `version`. Drawing the
    structure from here overlays it on the camera image."""

    type: Literal["pose"] = "pose"
    version: int
    pose: CameraPose
    inliers: int
    """2D-3D matches that agree with the pose: a confidence measure."""
    points: list[tuple[float, float, float]] = []
    """Points triangulated since the last pose, in the same frame: add them to structure
    `version`, so the overlay grows between rebuilds."""


class Finished(BaseModel):
    type: Literal["finished"] = "finished"
    frames: int
    complete: bool


class Error(BaseModel):
    type: Literal["error"] = "error"
    error: ScanError


ServerMessage = Ready | FrameAck | Progress | Structure | Pose | Finished | Error


def parse_frame(message: bytes) -> tuple[FrameHeader, bytes]:
    """Split a binary frame message into its header and image bytes. Raises ValueError."""
    if len(message) < 4:
        raise ValueError("frame message shorter than its length prefix")
    (length,) = struct.unpack(">I", message[:4])
    if 4 + length > len(message):
        raise ValueError("frame header length exceeds the message")
    try:
        header = FrameHeader.model_validate(json.loads(message[4 : 4 + length] or b"{}"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as error:
        raise ValueError(f"invalid frame header: {error}") from error
    return header, message[4 + length :]


def encode_frame(image: bytes, header: FrameHeader = FrameHeader()) -> bytes:
    """The inverse of `parse_frame`. What the frontend does in JS; used by the tests."""
    raw = header.model_dump_json(exclude_none=True).encode()
    return struct.pack(">I", len(raw)) + raw + image
