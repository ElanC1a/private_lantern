"""/api/twin: the room's digital twin, object by object (backend/twin/). Only adds routes;
nothing existing changed.

| Endpoint | What it does |
|----------|--------------|
| `POST /api/twin/scans/{id}/scene` | Builds the scan's scene in the background if it is missing or stale (once: not again while it is queued or being built). 202 with `{"status": ...}`; 503 `busy` when the job queue is full. |
| `GET /api/twin/scans/{id}/scene` | The `Scene` (twin/schema.py): structure, objects with class, box, confidence, observations. 404 `scene_not_ready` until built. |
| `GET /api/twin/scans/{id}/points` | The scene's object points, binary (below), for highlighting an object in the viewer. |
| `POST /api/twin/comparisons` | `{"before": id, "after": id}`. Builds both scenes, registers them and compares object by object, in the background. 202 with the `Comparison` (`processing`). |
| `GET /api/twin/comparisons/{id}` | The `Comparison`: registration (matrix, fitness, confidence, status) and the object changes. |

There is no list of all twin comparisons: it would hand every scan id to anyone (the id is the key).

Points, little-endian: uint32 N, then float32 N × 3 (x, y, z in the scan's model coordinates),
uint8 N × 3 (r, g, b), int16 N (index into the scene's `objects`, -1 for none).

Switch: `TWIN_ENABLED` (on unless 0/false/no/off). `TWIN_PERCEPTION`, `TWIN_DEVICE`: see twin/perception.py.
"""

import logging
import struct
import threading

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from twin.compare import compare_scans
from twin.errors import TwinError
from twin.pipeline import ensure_scene, load_points, load_scene, scene_is_current
from twin.perception import get_perception
from twin.schema import Comparison, Scene

from . import config, store, worker
from .schemas import http_error

log = logging.getLogger(__name__)


def _enabled() -> None:
    if not config.flag("TWIN_ENABLED"):
        raise http_error(404, "twin_disabled", "The digital twin is switched off on this server.", "Use the normal comparison.")


router = APIRouter(prefix="/api/twin", tags=["twin"], dependencies=[Depends(_enabled)])

_starting = threading.Lock()
"""Held while a twin comparison is saved and queued, and while one is read: one read in between
would see it `processing` with no job yet and report it cut off."""


def _key(comparison_id: str) -> str:
    """The worker's key of a twin comparison: one left `processing` that is neither queued nor
    running (worker.is_active) was cut off by a restart, and is reported as failed (`interrupted`),
    so the viewer makes a new one."""
    return f"twin-comparison:{comparison_id}"


class TwinComparisonRequest(BaseModel):
    before: str
    after: str


def _ok_scan(scan_id: str, which: str = "scan"):
    try:
        state = store.load_scan_state(scan_id)
    except store.NotFound:
        raise http_error(404, "scan_not_found", f"The {which} does not exist.", "Create and process it first.")
    if state.status != "ok":
        raise http_error(409, "scan_not_ready", f"The {which} is {state.status}.", "Wait until it is ok.")
    return store.scan_path(scan_id)


def _comparisons_dir():
    return config.comparisons_dir() / "twin"


def _comparison_file(comparison_id: str):
    if not config.ID_PATTERN.fullmatch(comparison_id):
        raise http_error(404, "comparison_not_found", "This comparison does not exist.", "Create a new one.")
    return _comparisons_dir() / f"{comparison_id}.json"


def _save(comparison: Comparison) -> None:
    _comparisons_dir().mkdir(parents=True, exist_ok=True)
    store.write_atomic(_comparison_file(comparison.id), comparison.model_dump_json(by_alias=True))


@router.post("/scans/{scan_id}/scene", status_code=202)
def request_scene(scan_id: str) -> dict:
    path = _ok_scan(scan_id)
    if scene_is_current(path, get_perception()):
        return {"status": "ok"}
    worker.enqueue(f"twin-scene:{scan_id}", _build_scene, scan_id)  # not again while one is queued or running
    return {"status": "processing"}


def _build_scene(scan_id: str) -> None:
    try:
        ensure_scene(store.scan_path(scan_id), scan_id=scan_id)
    except Exception:
        log.exception("twin scene of %s failed", scan_id)


@router.get("/scans/{scan_id}/scene")
def get_scene(scan_id: str) -> Scene:
    path = _ok_scan(scan_id)
    scene = load_scene(path)
    if scene is None:
        raise http_error(404, "scene_not_ready", "This scan's objects have not been found yet.", "POST /api/twin/scans/{id}/scene and try again shortly.")
    return scene


@router.get("/scans/{scan_id}/points", response_class=Response, responses={200: {"description": "Object points, binary (see the module docs)"}})
def get_points(scan_id: str) -> Response:
    path = _ok_scan(scan_id)
    if load_scene(path) is None:
        raise http_error(404, "scene_not_ready", "This scan's objects have not been found yet.", "Build its scene first.")
    data = load_points(path)
    xyz, rgb, owner = data["xyz"].astype("<f4"), data["rgb"].astype("u1"), data["owner"].astype("<i2")
    body = struct.pack("<I", len(xyz)) + xyz.tobytes() + rgb.tobytes() + owner.tobytes()
    return Response(body, media_type="application/octet-stream")


@router.post("/comparisons", status_code=202)
def create_comparison(request: TwinComparisonRequest) -> Comparison:
    if request.before == request.after:
        raise http_error(422, "same_scan", "Before and after are the same scan.", "Pick two different scans.")
    _ok_scan(request.before, "before scan")
    _ok_scan(request.after, "after scan")
    comparison = Comparison(id=config.new_id(), before=request.before, after=request.after, status="processing")
    with _starting:
        _save(comparison)
        try:
            worker.enqueue(_key(comparison.id), _compare, comparison.id)
        except worker.Busy:
            _comparison_file(comparison.id).unlink(missing_ok=True)
            raise
    return comparison


def _compare(comparison_id: str) -> None:
    """The job. Never raises: whatever happens ends in the comparison's file (as far as the disk
    allows), an unexpected crash as `failed` with `internal_error`."""
    try:
        comparison = Comparison.model_validate_json(_comparison_file(comparison_id).read_text())
    except Exception:  # gone or unreadable: there is no file to report to
        log.exception("twin comparison %s could not be read", comparison_id)
        return
    try:
        result = compare_scans(store.scan_path(comparison.before), store.scan_path(comparison.after), comparison.id,
                               before_id=comparison.before, after_id=comparison.after)
        result.created_at = comparison.created_at
    except TwinError as error:
        result = comparison.model_copy(update={"status": "failed", "error": error.as_dict()})
    except Exception:
        log.exception("twin comparison %s crashed", comparison_id)
        result = _crashed(comparison)
    try:
        _save(result)
    except Exception:
        log.exception("twin comparison %s could not be saved", comparison_id)
        try:
            _save(_crashed(comparison))
        except Exception:
            log.exception("could not mark twin comparison %s failed", comparison_id)


def _crashed(comparison: Comparison) -> Comparison:
    return comparison.model_copy(update={"status": "failed", "error": {
        "code": "internal_error", "message": "Something went wrong on our side while comparing the scans.", "hint": "Create the comparison again."}})


@router.get("/comparisons/{comparison_id}")
def get_comparison(comparison_id: str) -> Comparison:
    if not _comparison_file(comparison_id).is_file():
        raise http_error(404, "comparison_not_found", "This comparison does not exist.", "Create a new one.")
    return _load(comparison_id)


def _load(comparison_id: str) -> Comparison:
    with _starting:
        # First whether its job is there, then the file: a job saves its result before it leaves
        # the queue, so with no job the file read after is final.
        active = worker.is_active(_key(comparison_id))
        comparison = Comparison.model_validate_json(_comparison_file(comparison_id).read_text())
    if comparison.status == "processing" and not active:
        # Answered as failed, not written: a GET writes nothing, and the answer is the same every
        # time (no job will ever take it up again).
        comparison = comparison.model_copy(update={"status": "failed", "error": {
            "code": "interrupted", "message": "The server restarted while comparing these scans.", "hint": "Open the Objects view again to compare them anew."}})
    return comparison
