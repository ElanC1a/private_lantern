"""Background jobs: reconstruction of a scan and comparison of two scans.

One job at a time: COLMAP uses every core, so a second one would only slow both down. Jobs wait in
line and the status files tell the phone what is going on. Jobs never raise: whatever happens ends
up in the status file (an unexpected crash as `failed` with `internal_error`, written as far as the
disk allows, and logged).

Every job has a key (`scan:<id>`, `comparison:<id>`, ...) and `enqueue` keeps the keys of the jobs
queued or running in this process. That tells a scan left `processing` by a job that is gone (it
can be deleted) from one still in line, keeps the same job from being queued twice, and caps the
line at MAX_QUEUED (503 `busy` beyond).
"""

import logging
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from changes import compare
from changes.alignment import Alignment, AlignmentError, align
from changes.names import NamedObject
from models import ProcessingProgress, ReconstructionResult, ScanError
from reconstruction import Scan, VideoRequirementError, process_scan
from reconstruction.sfm import SfmOptions
from reconstruction.xr import INFO_FILE
from twin.pipeline import load_scene

from . import config, prepare, store
from .schemas import Transform

log = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="job")

MAX_QUEUED = 20
"""Jobs queued or running at most. A scan takes minutes, so 20 is an hour or more of work: beyond
it the server says it is busy (503) rather than taking work it would only finish much later."""

_active: set[str] = set()
"""Keys of the jobs queued or running in this process."""
_guard = threading.Lock()


class Busy(Exception):
    """The queue is full: answered as 503 `busy` (main.py)."""


def submit(job, *args) -> None:
    """Queue `job(*args)`. Tests replace this with a function that runs the job right away."""
    _executor.submit(job, *args)


def enqueue(key: str, job: Callable, *args) -> bool:
    """Queue `job(*args)` under `key`, unless a job with that key is queued or running already
    (then False). Raises Busy when MAX_QUEUED jobs are."""
    with _guard:
        if key in _active:
            return False
        if len(_active) >= MAX_QUEUED:
            raise Busy(key)
        _active.add(key)
    try:
        submit(_tracked, key, job, *args)
    except BaseException:
        _finished(key)
        raise
    return True


def is_active(key: str) -> bool:
    """A job with this key is queued or running in this process."""
    with _guard:
        return key in _active


def scan_key(scan_id: str) -> str:
    """The key of a scan's processing, whichever pipeline (classic, video, AR)."""
    return f"scan:{scan_id}"


def _tracked(key: str, job: Callable, *args) -> None:
    try:
        job(*args)
    except Exception:  # jobs catch their own; this only keeps the key from staying forever
        log.exception("job %s crashed", key)
    finally:
        _finished(key)


def _finished(key: str) -> None:
    with _guard:
        _active.discard(key)


def run_scan(scan_id: str, process: Callable[..., ReconstructionResult] | None = None) -> None:
    """Build the scan's model: `process(scan_dir, on_progress=...)`, reconstruction's
    `process_scan` unless given (api/xr.py passes `process_xr_scan`)."""
    process = process or process_scan  # looked up now, so tests can replace process_scan
    try:
        with prepare.exclusive(scan_id):  # waits for a prepare still working on the scan's database
            result = process(store.scan_path(scan_id), on_progress=lambda progress: _report(scan_id, progress))
        store.save_scan_state(scan_id, store.ScanState(status=result.status, result=result))
    except store.NotFound:
        return  # deleted meanwhile: nothing to report to
    except Exception:  # reconstruction reports its own failures; this is a bug, ours or a library's
        log.exception("processing scan %s crashed", scan_id)
        _fail_scan(scan_id, "internal_error", "Something went wrong on our side while building the 3D model.", "Process the scan again.")


def run_video_scan(scan_id: str) -> None:
    """Split the uploaded video into the scan's frames, delete the video, then process the scan."""
    def progress(done: int, total: int) -> None:
        if done == 1 or done == total or done % 10 == 0:
            _report(scan_id, ProcessingProgress(stage="video", message=f"Reading the video: frame {done} of {total}", done=done, total=total))
        if total <= SfmOptions().max_mapped_frames:  # longer: processing picks frames from the whole video
            prepare.frames_added(scan_id, done)  # about one frame per part of the video

    try:
        path = store.scan_path(scan_id)
        try:
            Scan(path).add_video(path / "upload" / "video", on_progress=progress)
        finally:
            shutil.rmtree(path / "upload", ignore_errors=True)
    except store.NotFound:
        return  # deleted meanwhile
    except VideoRequirementError as error:
        return _fail_scan(scan_id, "video_unusable", str(error), "Record the room again (see what a video needs on the Upload page).")
    except Exception:
        log.exception("splitting the video of scan %s crashed", scan_id)
        return _fail_scan(scan_id, "internal_error", "Something went wrong on our side while reading the video.", "Upload the video again.")
    run_scan(scan_id)


def _fail_scan(scan_id: str, code: str, message: str, hint: str) -> None:
    """End the scan `failed`, as far as the disk allows: never raises (a job must not), logs instead."""
    try:
        path = store.scan_path(scan_id)
        error = ScanError(code=code, message=message, hint=hint)
        result = ReconstructionResult(status="failed", error=error, num_frames=len(Scan(path).frame_names()))
        store.save_scan_state(scan_id, store.ScanState(status="failed", result=result))
    except store.NotFound:
        pass  # deleted meanwhile
    except Exception:
        log.exception("could not mark scan %s failed", scan_id)


def _report(scan_id: str, progress: ProcessingProgress) -> None:
    """Called by reconstruction at every step (a few dozen times per scan): the phone polls the status."""
    store.save_scan_state(scan_id, store.ScanState(status="processing", progress=progress))


def comparison_key(comparison_id: str) -> str:
    return f"comparison:{comparison_id}"


def run_comparison(comparison_id: str) -> None:
    try:
        comparison = store.load_comparison(comparison_id)
    except Exception:  # gone or unreadable: there is no file to report to
        log.exception("comparison %s could not be read", comparison_id)
        return
    try:
        before = Scan(store.scan_path(comparison.before)).load_model()
        after = Scan(store.scan_path(comparison.after)).load_model()
        options = config.compare_options()
        metric = _in_metres(comparison.before) and _in_metres(comparison.after)
        transform = align(before, after, metric=metric)
        changes = compare(before, after, after_to_before=transform, options=options, metric=metric,
                          named=(_named_objects(comparison.before), _named_objects(comparison.after)))
    except AlignmentError as error:
        update = {
            "status": "failed",
            "error": ScanError(
                code="alignment_failed",
                message=str(error),
                hint="Film both recordings the same way: same phone, similar path, the whole room.",
            ),
        }
    except Exception:
        log.exception("comparison %s crashed", comparison_id)
        update = {
            "status": "failed",
            "error": ScanError(
                code="internal_error",
                message="Something went wrong on our side while comparing the scans.",
                hint="Create the comparison again.",
            ),
        }
    else:
        update = {"status": "ok", "changes": changes}
    try:  # also a crash here ends the comparison failed, not processing forever
        if update["status"] == "ok":
            update["after_to_before"] = _transform(transform)
        store.save_comparison(comparison.model_copy(update=update))
    except Exception:
        log.exception("comparison %s could not be saved", comparison_id)
        _fail_comparison(comparison)


def _fail_comparison(comparison) -> None:
    """End the comparison `failed` with `internal_error`, as far as the disk allows; never raises."""
    error = ScanError(code="internal_error", message="Something went wrong on our side while comparing the scans.", hint="Create the comparison again.")
    try:
        store.save_comparison(comparison.model_copy(update={"status": "failed", "changes": None, "after_to_before": None, "error": error}))
    except Exception:
        log.exception("could not mark comparison %s failed", comparison.id)


def _in_metres(scan_id: str) -> bool:
    """An AR scan's model is in metres: it has model_info.json (reconstruction/xr, as twin/scan.py reads it)."""
    return (store.scan_path(scan_id) / INFO_FILE).is_file()


def _named_objects(scan_id: str) -> list[NamedObject]:
    """The objects the twin has named in the scan, if it has already built the scan's scene (this
    does not build it: that takes minutes). Never raises: the names are only a nicety."""
    try:
        scene = load_scene(store.scan_path(scan_id))
    except Exception:
        log.exception("could not read the twin scene of %s", scan_id)
        return []
    if scene is None:
        return []
    return [NamedObject(o.label, o.centre, o.size) for o in scene.objects if o.category == "object" and o.label != "object"]


def _transform(alignment: Alignment) -> Transform:
    return Transform(
        scale=alignment.scale,
        rotation=alignment.rotation.tolist(),
        translation=tuple(alignment.translation.tolist()),
    )
