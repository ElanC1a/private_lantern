"""Reconstruction: turns the frames of a scan into a 3D model. Owner: Vincent.

How the API uses it (see README.md):

1. `Scan(path).add_frame(...)` for every frame the phone uploads (POST /api/scans/{id}/frames).
   The live service (`live/`) stores its frames the same way.
2. `process_scan(path)` in a background worker (POST /api/scans/{id}/process). It returns a
   `ReconstructionResult`: ok, incomplete (more frames can fix it) or failed.
3. `Scan(path).load_model()` for GET /api/scans/{id}/model.

Pipeline (COLMAP via pycolmap), see README.md for what each step does and costs:

0. `frames`: scans with more than 300 frames are mapped from the sharpest frame of each of 300
   equal stretches (a video split at 3 frames per second has ~360 for 2 minutes).
1. `sfm`: SIFT features, matching of neighbouring and look-alike frames (`pairs`: closes loops around
   the room at a fraction of every pair), then global mapping
   with self-calibration of the focal length. Mapping starts from the live service's lens if the
   scan was recorded live, else from a quick estimate on a subset of the frames, so one full
   pass is usually enough. Features come from the full frames (the live service's are smaller).
2. `consistency`: drop frames the rest of the model does not hold in place (placed outside the
   room, sharing few points with it).
3. `pointcloud`: keep well-observed points, drop outliers, rotate so +y is up, centre on the origin.

While it runs, `preview` reports progress, writes a preview of the model after every step of the
mapper (so a viewer can show it filling in) and times every stage. `benchmark` measures it all.

The model is in COLMAP units, not metres: one scan has no absolute scale.
"""

import logging
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from models import ProcessingProgress, ReconstructionResult, RoomModel, ScanError

from .frames import FrameOptions, VideoRequirementError, VideoRequirements, check_video, extract_keyframes, pick_sharpest, probe_video
from .photos import PhotoOptions, write_photos
from .pointcloud import PointCloudOptions, extract_cloud, upright_transform
from .preview import Progress, decode_preview, load_preview_info, preview_file
from .scan import FrameError, FrameLimits, Scan
from .sfm import ReconstructionError, SfmOptions, run_sfm

__all__ = [
    "FrameError", "FrameLimits", "Options", "ReconstructionError", "Scan", "VideoRequirementError",
    "decode_preview", "load_preview_info", "preview_file", "process_scan", "reconstruct_scan", "reconstruct_video",
]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Options:
    sfm: SfmOptions = field(default_factory=SfmOptions)
    points: PointCloudOptions = field(default_factory=PointCloudOptions)
    photos: PhotoOptions = field(default_factory=PhotoOptions)
    video: VideoRequirements = field(default_factory=VideoRequirements)
    """Only for `reconstruct_video`."""
    frames: FrameOptions = field(default_factory=FrameOptions)
    """Only for `reconstruct_video`."""


def process_scan(
    scan_dir: Path,
    options: Options = Options(),
    on_progress: Callable[[ProcessingProgress], None] | None = None,
) -> ReconstructionResult:
    """Build the 3D model of a scan from its stored frames and report how it went.

    Blocks for up to a few minutes and uses all CPU cores: call it from a worker, not from a
    request handler. Never raises: problems with the recording come back as `incomplete` or
    `failed` with an error for the user, unexpected errors as `failed` with code `internal_error`
    (and are logged). Must not run while frames are still being added to the scan.

    `on_progress`, if given, is called at every step with a `ProcessingProgress`, and previews of
    the model are written as it gets built (see preview.py). It is called from this thread.
    How long each stage took is logged; pass a `Progress` to `reconstruct_scan` to read it.
    """
    scan = Scan(scan_dir)
    num_frames = len(scan.frame_names())
    try:
        model, num_registered = reconstruct_scan(scan, options, on_progress)
    except ReconstructionError as error:
        return ReconstructionResult(status=error.status, error=error.error, num_frames=num_frames)
    except Exception:
        log.exception("reconstruction of %s crashed", scan_dir)
        return ReconstructionResult(
            status="failed",
            num_frames=num_frames,
            error=ScanError(
                code="internal_error",
                message="Something went wrong on our side while building the 3D model.",
                hint="Try processing the scan again.",
            ),
        )
    return ReconstructionResult(status="ok", num_frames=num_frames, num_registered=num_registered, num_points=len(model.points))


def reconstruct_scan(
    scan: Scan,
    options: Options = Options(),
    on_progress: Callable[[ProcessingProgress], None] | None = None,
    progress: Progress | None = None,
) -> tuple[RoomModel, int]:
    """Like `process_scan`, but raises `ReconstructionError` and returns the model and the number of
    registered frames. Leaves its files in the scan directory: `database.db`, `model/` (upright
    COLMAP model, opens in the COLMAP GUI), `points.ply`, `room_model.json`, and the photos with
    their camera positions (`cameras.json`, `photos/`, see photos.py).

    Pass `progress` instead of `on_progress` to read the stage timings (`progress.timings`) and
    the number of full mapping passes (`progress.mapping_passes`) afterwards.
    """
    started = time.monotonic()
    frames = scan.frames()
    names = pick_sharpest([f.name for f in frames], [f.sharpness for f in frames], options.sfm.max_mapped_frames)
    if len(names) < len(frames):
        log.info("mapping the sharpest %d of %d frames", len(names), len(frames))
    progress = progress or Progress(scan, on_progress)
    if len(names) >= options.sfm.min_frames:
        progress.stage("features", f"Finding features: 0 of {len(names)} frames", 0, len(names))
        progress.live_model()  # something to look at while the full model is built
    reconstruction = run_sfm(scan.frames_dir, names, scan.root, options.sfm, progress, _live_lens(scan, options.sfm),
                             {f.name: f.sharpness for f in frames})
    progress.stage("finishing", "Cleaning up the model")
    reconstruction.transform(upright_transform(reconstruction))
    scan.model_dir.mkdir(exist_ok=True)
    reconstruction.write(scan.model_dir)

    cloud = extract_cloud(reconstruction, scan.frames_dir, options.points)
    _write_ply(scan.points_path, cloud.xyz, cloud.rgb, cloud.normals)
    model = RoomModel(points=[tuple(p) for p in cloud.xyz.tolist()])
    scan.room_model_path.write_text(model.model_dump_json())
    write_photos(scan, reconstruction, options.photos)
    progress.model(reconstruction, "final", cloud=cloud)  # carries the colours and normals of `model`
    log.info(
        "reconstruction done: %d points in %.0fs, %d mapping pass(es), seconds per stage %s",
        len(cloud.xyz), time.monotonic() - started, progress.mapping_passes, progress.finish(),
    )
    return model, reconstruction.num_reg_images()


def _live_lens(scan: Scan, options: SfmOptions):
    """The camera of the live service's rough model, if it placed enough frames to trust it."""
    if not options.reuse_live_lens:
        return None
    live = scan.load_live_model()
    if live is None or live.num_reg_images() < options.min_frames:
        return None
    return live.cameras[next(iter(live.cameras))]


def reconstruct_video(video: Path, work_dir: Path, options: Options = Options()) -> RoomModel:
    """Turn a video into a scan in `work_dir` (keyframes as its frames), then reconstruct it.

    For the command line and the tests; the app itself uploads frames. Raises
    `VideoRequirementError` if the video does not meet the recording requirements and
    `ReconstructionError` if COLMAP cannot build a usable model.
    """
    info = probe_video(video)
    check_video(info, options.video)
    log.info("video: %dx%d, %.0fs at %.0f fps", info.width, info.height, info.duration, info.fps)
    scan = Scan(work_dir)
    # Start from a clean scan: the database must not hold keyframes from an earlier run.
    shutil.rmtree(scan.frames_dir, ignore_errors=True)
    scan.database.unlink(missing_ok=True)
    names = extract_keyframes(video, scan.frames_dir, options.frames, total=info.num_frames)
    log.info("extracted %d keyframes", len(names))
    model, _ = reconstruct_scan(scan, options)
    return model


def _write_ply(path: Path, xyz: np.ndarray, rgb: np.ndarray, normals: np.ndarray,
               errors: np.ndarray | None = None, tiers: np.ndarray | None = None) -> None:
    """Binary PLY of the points; with `errors` and `tiers` (AR scans, see RoomModel) also the
    vertex properties `error` (float, metres) and `tier` (uchar)."""
    extra = errors is not None and tiers is not None
    header = (
        "ply\nformat binary_little_endian 1.0\n"
        f"element vertex {len(xyz)}\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property float nx\nproperty float ny\nproperty float nz\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\n"
        + ("property float error\nproperty uchar tier\n" if extra else "")
        + "end_header\n"
    )
    fields = [("xyz", "<f4", 3), ("normal", "<f4", 3), ("rgb", "u1", 3)] + ([("error", "<f4"), ("tier", "u1")] if extra else [])
    data = np.empty(len(xyz), dtype=np.dtype(fields))
    data["xyz"], data["normal"], data["rgb"] = xyz, normals, rgb
    if extra:
        data["error"], data["tier"] = errors, tiers
    with path.open("wb") as f:
        f.write(header.encode())
        f.write(data.tobytes())
