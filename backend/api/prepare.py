"""Work on a scan while its frames still arrive (reconstruction/prepare.py), so processing has less
left to do when the phone taps "Finish".

- When: every `BATCH` new frames (`frames_added`, called by the frame uploads, the XR keyframes and
  the server's video split), a prepare of that scan is queued. One call prepares at most
  `MAX_FRAMES` frames and queues the next if more are waiting.
- Where: its own thread, one for all scans (never two prepares at once, and never in the
  processing queue, so it holds up no other scan), on `THREADS` cores.
- With processing: one SQLite database is written by both, so they never run at the same time on
  a scan. Processing holds `exclusive(scan_id)`: a prepare running on the scan stops after its
  current step (`STEP` frames or one round of matching, a few seconds), and one that starts
  while processing holds it does nothing.
  Processing then does whatever is left itself, as it always did.
- Failures: a prepare that fails is logged and forgotten; processing does the work itself. COLMAP
  writes each frame's features and each batch of matches in one transaction, so a prepare killed
  by a restart leaves complete entries, which processing reuses, and nothing half-written.

Live scans are not prepared: their frames go to the live session, which already uses the cores
for its own model while the phone records.
"""

import logging
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field

from reconstruction import Options
from reconstruction.prepare import prepare_scan
from reconstruction.sfm import SfmOptions
from reconstruction.xr import XrOptions
from reconstruction.xr.triangulate import TriangulationOptions

from . import store

log = logging.getLogger(__name__)

BATCH = 10
"""New frames before a prepare is queued: at 2 frames per second, one every 5 s."""

MAX_FRAMES = 20
"""Frames one prepare works on, so processing never waits long for one to finish."""

THREADS = 4
"""Cores a prepare uses: the phone's uploads and other scans' processing keep the rest."""

STEP = 10
"""Frames per feature extraction call: a prepare can stop after each. Each call costs about a second
to start (measured under load), so smaller steps would make prepare fall behind the phone."""

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prepare")


def submit(job, *args) -> None:
    """Queue `job(*args)` in the prepare thread. Tests replace this."""
    _executor.submit(job, *args)


@dataclass
class _Scan:
    lock: threading.Lock = field(default_factory=threading.Lock)
    """Held while a prepare or processing works on the scan's database."""
    stop: threading.Event = field(default_factory=threading.Event)
    """Set while processing waits for the lock."""
    queued: bool = False
    queued_at: int = 0
    """Frames the scan had when the last prepare was queued."""


_scans: dict[str, _Scan] = {}
_guard = threading.Lock()


def _scan(scan_id: str) -> _Scan:
    with _guard:
        return _scans.setdefault(scan_id, _Scan())


def frames_added(scan_id: str, num_frames: int) -> None:
    """Called after frames were stored: the scan has `num_frames` now. Cheap; queues a prepare
    every `BATCH` frames."""
    scan = _scan(scan_id)
    with _guard:
        if scan.queued or num_frames - scan.queued_at < BATCH:
            return
        scan.queued, scan.queued_at = True, num_frames
    submit(_run, scan_id)


@contextmanager
def exclusive(scan_id: str) -> Iterator[None]:
    """Hold this while processing the scan: stops a prepare running on it, and keeps others off."""
    scan = _scan(scan_id)
    scan.stop.set()
    with scan.lock:
        scan.stop.clear()  # prepares cannot take the lock now
        yield


def forget(scan_id: str) -> None:
    """The scan was deleted."""
    with _guard:
        _scans.pop(scan_id, None)


def _options() -> tuple[Options, XrOptions]:
    """Processing's options (so the work is the same) on fewer cores."""
    return (Options(sfm=SfmOptions(num_threads=THREADS, extraction_batch=STEP)),
            XrOptions(triangulation=TriangulationOptions(num_threads=THREADS, extraction_batch=STEP)))


def _run(scan_id: str) -> None:
    scan = _scan(scan_id)
    with _guard:
        scan.queued = False
    if not scan.lock.acquire(blocking=False):
        return  # being processed: processing does the work
    more = False
    try:
        path = store.scan_path(scan_id)
        if store.load_scan_state(scan_id).status in ("ok", "failed"):
            return  # processed meanwhile
        options, xr_options = _options()
        done = prepare_scan(path, options, xr_options, max_frames=MAX_FRAMES, should_stop=scan.stop.is_set)
        more = done.extracted >= MAX_FRAMES
    except store.NotFound:
        return  # deleted meanwhile
    except Exception:
        log.exception("preparing scan %s failed; processing will do that work itself", scan_id)
    finally:
        scan.lock.release()
    if more:  # it lags behind: carry on with the frames that are waiting
        with _guard:
            if scan.queued:
                return
            scan.queued = True
        submit(_run, scan_id)
