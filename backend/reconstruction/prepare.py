"""Work on a scan that can start while its frames still arrive, so processing has less left to do.

`prepare_scan(path)` can be called any number of times while frames are added (after each frame,
or every few): it does the work on the new frames that processing would do on them anyway, into
the same `database.db`, where processing finds and skips it. Calling it never changes what
processing produces (same features, same camera, a subset of the pairs it would match), only how
long processing takes. Not calling it changes nothing either.

- Classic scans (Upload): full-size SIFT of every new frame, and matches between each frame and
  the frames just before it (`PairOptions.neighbours`), for every such pair not matched yet. About 7-15 s of features and a third of the 11-26 s
  of matching, for 120 frames on 16 cores (README.md, "Steps"). The look-alike pairs need every
  frame, and mapping is global: both stay in processing.
- XR scans: SIFT with the phone's lens, about 8 of ~33 s. XR pairs are chosen from all poses at
  once, so matching stays in processing.

The caller must make sure that this and processing never run at the same time on one scan (one
SQLite database, written by both): the API (api/prepare.py) has processing wait for a call still
running. It uses `options.sfm.num_threads` / `triangulation.num_threads` cores: give it few while
a phone is still recording, so it does not slow down the upload. `max_frames` bounds the work of
one call. Classic scans with more than `SfmOptions.max_mapped_frames` frames are left alone:
processing maps the sharpest frame of each stretch of the whole scan, unknown until the end.

A call stopped half-way (a restart) leaves nothing half-written: COLMAP writes each frame's
features, and each batch of matches with its verified geometry, in one transaction. The next call,
or processing, does the rest. Checked by killing it (SIGKILL) 50 times at random points of a
120-frame scan, 6 of them while matching: the database passed SQLite's integrity check every
time, with no frame lacking keypoints or descriptors and no matches lacking their geometry, and
finishing gave the same 120 frames and 924 matched pairs as a run never stopped.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pycolmap

from . import Options
from .scan import Scan
from .sfm import extract_features
from .xr import XrOptions
from .xr.capture import XrScan
from .xr.triangulate import extract as extract_xr, phone_lenses_only

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Prepared:
    extracted: int = 0
    """Frames whose features were extracted by this call."""
    matched: int = 0
    """Frame pairs matched by this call."""


def prepare_scan(scan_dir: Path, options: Options = Options(), xr_options: XrOptions = XrOptions(),
                 max_frames: int | None = None, should_stop: Callable[[], bool] = lambda: False) -> Prepared:
    """Do the work on frames added since the last call. Picks the pipeline from the scan (XR or classic).

    `max_frames` limits one call to the first that many new frames (in arrival order), so a call
    takes a few seconds however far it lags behind; call again for the rest. `should_stop` is asked
    between steps (each `options.sfm.extraction_batch` / `triangulation.extraction_batch` frames,
    and before matching): once it is true, the call returns, leaving the rest to the next call or
    to processing."""
    xr = XrScan(scan_dir)
    if xr.is_xr():
        return _prepare_xr(xr, xr_options, max_frames, should_stop)
    return _prepare_classic(Scan(scan_dir), options, max_frames, should_stop)


def _images(database: Path) -> dict[str, int]:
    if not database.exists():
        return {}
    db = pycolmap.Database.open(database)
    try:
        return {image.name: image.image_id for image in db.read_all_images()}
    finally:
        db.close()


def _prepare_classic(scan: Scan, options: Options, max_frames: int | None, should_stop: Callable[[], bool]) -> Prepared:
    names = scan.frame_names()  # arrival order, as processing maps them
    if len(names) > options.sfm.max_mapped_frames:
        # Processing maps the sharpest frame of each stretch of the whole scan: which frames that
        # is is only known at the end, and most of the others would be extracted for nothing.
        return Prepared()
    present = _images(scan.database)
    new = [name for name in names if name not in present][:max_frames]
    batch = options.sfm.extraction_batch
    for start in range(0, len(new), batch):
        if should_stop():
            return Prepared(extracted=start)
        extract_features(scan.database, scan.frames_dir, new[start : start + batch], options.sfm)

    # Each frame with its next `neighbours` frames, as pairs.frame_pairs does (processing maps every
    # frame of a scan this short), between frames extracted so far and not matched yet. Not only
    # the new frames: pairs a call that was stopped (a restart) did not get to are matched now.
    neighbours = options.sfm.pairs.neighbours
    ids = _images(scan.database)
    pairs = [
        (names[i], names[j])
        for i in range(len(names))
        for j in range(i + 1, min(len(names), i + 1 + neighbours))
        if names[i] in ids and names[j] in ids  # frames past `max_frames` come next call
    ]
    if not pairs or should_stop():
        return Prepared(extracted=len(new))
    db = pycolmap.Database.open(scan.database)
    try:
        # Matches without their verified geometry: matching stopped in between; COLMAP verifies those again.
        pairs = [(a, b) for a, b in pairs if not (db.exists_matches(ids[a], ids[b]) and db.exists_two_view_geometry(ids[a], ids[b]))]
    finally:
        db.close()
    if pairs:
        pair_file = scan.root / "prepare-pairs.txt"
        pair_file.write_text("".join(f"{a} {b}\n" for a, b in pairs))
        matching = pycolmap.FeatureMatchingOptions()
        matching.num_threads = options.sfm.num_threads
        pairing = pycolmap.ImportedPairingOptions()
        pairing.match_list_path = str(pair_file)
        pycolmap.match_image_pairs(scan.database, matching_options=matching, pairing_options=pairing)
        pair_file.unlink()
    log.info("prepared %s: %d frames extracted, %d pairs matched", scan.root.name, len(new), len(pairs))
    return Prepared(extracted=len(new), matched=len(pairs))


def _prepare_xr(xr: XrScan, options: XrOptions, max_frames: int | None, should_stop: Callable[[], bool]) -> Prepared:
    database = xr.scan.database
    if not phone_lenses_only(database):
        return Prepared()  # processing replaces this database anyway
    present = _images(database)
    # Blurry ones are only judged at processing (their neighbours are needed). Depth-only frames
    # have no features to match (and a small photo): processing never extracts them either.
    frames = [f for f in xr.frames() if f.tracking and not f.depth_only and f.name not in present][:max_frames]
    before = len(present)
    batch = options.triangulation.extraction_batch
    for start in range(0, len(frames), batch):
        if should_stop():
            break
        extract_xr(database, xr.scan.frames_dir, frames[start : start + batch], options.triangulation, None)
    extracted = len(_images(database)) - before
    log.info("prepared XR scan %s: %d frames extracted", xr.root.name, extracted)
    return Prepared(extracted=extracted)
