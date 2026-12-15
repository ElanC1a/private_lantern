"""/api/xr/scans: scans recorded in the AR mode of New scan (experimental WebXR pipeline, see
reconstruction/xr/). Owner of this file: Vincent (it only adds routes; nothing existing changed).

The phone does the real-time work itself (tracking, keyframes, guidance) and sends keyframes
with their WebXR pose, lens and depth here. An XR scan is an ordinary scan directory with an
`xr/` folder, so `GET /api/scans/{id}` (status, progress, preview), `/model`, `/cameras`,
`/frames/{name}` and comparisons work for it unchanged. Only these differ:

| Endpoint | What it does |
|----------|--------------|
| `POST /api/xr/scans` | Creates a scan marked as XR. 201 with the scan. |
| `POST /api/xr/scans/{id}/frames` | Multipart: `file` (JPEG), `meta` (JSON: pose, intrinsics, ...), optional `depth` (uint16 mm). 201, or 422 with the `ScanError`. |
| `POST /api/xr/scans/{id}/session` | JSON the phone measured (coverage, its own timings), kept with the scan. 204. |
| `POST /api/xr/scans/{id}/map` | The phone's map of the room (`RoomMap`, reconstruction/xr/roommap.py), kept as `xr/room_map.json`. 204, or 422. |
| `POST /api/xr/scans/{id}/process` | Starts `process_xr_scan` in the background, 202. |
| `GET /api/xr/scans/{id}/info` | `XrModelInfo` of an `ok` scan: metres, size, seconds per stage, the phone's report. |

To remove the WebXR pipeline altogether, see "Removing AR" in reconstruction/README.md.
"""

import json

from fastapi import APIRouter, Body, File, Form, Response, UploadFile
from pydantic import ValidationError

from reconstruction import FrameError
from reconstruction.xr import XrScan, load_info, process_xr_scan
from reconstruction.xr.roommap import RoomMap

from . import prepare, store, worker
from .scans import MAX_FRAME_BYTES, can_process, load_scan, scan_lock, scan_response, start_processing
from .schemas import FrameResponse, ScanResponse, http_error

router = APIRouter(prefix="/api/xr/scans", tags=["xr"])

MAX_DEPTH_BYTES = 2 * 320 * 320
MAX_SESSION_BYTES = 256 * 1024
MAX_MAP_BYTES = 8 * 1024 * 1024


def _load_xr(scan_id: str):
    path, state = load_scan(scan_id)
    if not XrScan(path).is_xr():
        raise http_error(409, "not_an_xr_scan", "This scan was not recorded in AR mode.", "Use the normal scan endpoints for it.")
    return path, state


@router.post("", status_code=201)
def create_xr_scan() -> ScanResponse:
    scan_id = store.create_scan()
    path, state = load_scan(scan_id)
    XrScan(path).start()
    return scan_response(scan_id, path, state)


@router.post("/{scan_id}/frames", status_code=201)
def add_xr_frame(scan_id: str, file: UploadFile = File(...), meta: str = Form(...), depth: UploadFile | None = File(None)) -> FrameResponse:
    """One keyframe while the scan is `collecting` (or `incomplete`)."""
    path, state = _load_xr(scan_id)
    if state.status not in ("collecting", "incomplete"):
        raise http_error(409, "scan_not_collecting", f"The scan is {state.status}, so it takes no more frames.", "Start a new XR scan.")
    data = file.file.read(MAX_FRAME_BYTES + 1)
    if len(data) > MAX_FRAME_BYTES:
        raise http_error(413, "frame_too_large", "The frame is larger than 20 MB.", "Send JPEG frames, not raw images.")
    depth_data = depth.file.read(MAX_DEPTH_BYTES + 1) if depth is not None else None
    if depth_data is not None and len(depth_data) > MAX_DEPTH_BYTES:
        raise http_error(413, "depth_too_large", "The depth map is too large.", "Send at most 320 x 320 depth values.")
    try:
        fields = json.loads(meta)
        if not isinstance(fields, dict):
            raise ValueError
    except ValueError:
        raise http_error(422, "invalid_metadata", "The frame's metadata is not a JSON object.", "Send the pose and intrinsics as JSON in `meta`.")
    scan = XrScan(path)
    try:
        frame = scan.add_frame(data, fields, depth_data)
    except FrameError as error:
        raise http_error(422, error.error.code, error.error.message, error.error.hint)
    num_frames = len(scan.scan.frame_names())
    prepare.frames_added(scan_id, num_frames)
    return FrameResponse(name=frame.name, num_frames=num_frames)


@router.post("/{scan_id}/session", status_code=204)
def save_session(scan_id: str, report: dict = Body(...)) -> Response:
    """What the phone measured during the scan, stored as `xr/session.json` and reported back in `/info`."""
    path, _ = _load_xr(scan_id)
    text = json.dumps(report)
    if len(text) > MAX_SESSION_BYTES:
        raise http_error(413, "session_too_large", "The session report is too large.", "Send a summary, not raw data.")
    XrScan(path).save_session(report)
    return Response(status_code=204)


@router.post("/{scan_id}/map", status_code=204)
def save_room_map(scan_id: str, room_map: dict = Body(...)) -> Response:
    """The phone's map of the room at the end of the scan: cells, WebXR's planes, the path."""
    path, _ = _load_xr(scan_id)
    text = json.dumps(room_map)
    if len(text) > MAX_MAP_BYTES:
        raise http_error(413, "map_too_large", "The room map is too large.", "Send the map's cells and planes, not raw depth.")
    try:
        parsed = RoomMap.model_validate(room_map)
    except ValidationError as error:
        raise http_error(422, "invalid_room_map", f"The room map does not have the expected shape: {error.errors()[0]['msg']}.", "Send roomMap.js's export().")
    scan = XrScan(path)
    scan.start()
    scan.room_map_path.write_text(parsed.model_dump_json())
    return Response(status_code=204)


@router.post("/{scan_id}/process", status_code=202)
def process(scan_id: str) -> ScanResponse:
    """Start the WebXR reconstruction in the background. Poll `GET /api/scans/{id}`."""
    with scan_lock(scan_id):  # a second POST waits, then sees `processing` (api/scans.py)
        path, state = _load_xr(scan_id)
        if not can_process(state):
            raise http_error(409, "scan_not_processable", f"The scan is {state.status}.", "Start a new XR scan.")
        new = store.ScanState(status="processing")
        start_processing(scan_id, state, new, worker.run_scan, process_xr_scan)  # the same job, with the AR pipeline
    return scan_response(scan_id, path, new)


@router.get("/{scan_id}/info")
def get_info(scan_id: str):
    """The model's `XrModelInfo` (reconstruction/xr/__init__.py), once the scan is `ok`."""
    path, state = _load_xr(scan_id)
    info = load_info(path)
    if state.status != "ok" or info is None:
        raise http_error(409, "scan_not_ready", f"The scan is {state.status}, so it has no model info.", "Wait until its status is ok.")
    return info

