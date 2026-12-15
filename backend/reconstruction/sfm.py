"""Structure from motion with COLMAP (pycolmap): keyframes -> sparse 3D reconstruction."""

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

import pycolmap

from models import ScanError

from .consistency import ConsistencyOptions, drop_detached
from .frames import pick_sharpest
from .pairs import PairOptions, frame_pairs
from .preview import Progress

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SfmOptions:
    max_num_features: int = 4096
    """SIFT features per image. More is slower to match but more robust in plain rooms."""

    feature_image_size: int | None = None
    """Longest image side SIFT runs on; COLMAP scales the keypoints back to the frame, so the lens
    stays in the frame's pixels. None: the frame as stored. The live service uses 640 (twice as
    fast per frame, see live/mapper.py); processing keeps the full frame."""

    matching: Literal["retrieval", "exhaustive", "sequential"] = "retrieval"
    """Which frame pairs to match.

    retrieval: each frame with its next few frames and the frames that look most alike (pairs.py),
        which include the loop closures (the camera coming back to a place it filmed before). A
        quarter of the pairs of exhaustive matching for 120 frames, a fifth for 150; scans under
        `pairs.exhaustive_below` frames match every pair.
    exhaustive: every pair. Grows with the square of the frame count (11,175 pairs for 150 frames).
    sequential: only frames close in time. Used while scanning (live/mapper.py); drifts on loops.
    """

    pairs: PairOptions = field(default_factory=PairOptions)
    """For retrieval matching."""

    retry_exhaustive_below: float = 0.8
    """Retrieval matching: if mapping places fewer than this share of the frames, or fails, the
    remaining pairs are matched too and mapping runs again. Retrieval misses pairs where frames do
    not look distinctive (blank or patterned walls); this makes such scans cost what they did
    before instead of failing."""

    sequential_overlap: int = 10
    """For sequential matching: each frame is matched with this many following frames."""

    mapper: Literal["global", "incremental"] = "global"
    """global: COLMAP's global SfM (formerly GLOMAP). Solves all camera poses at once, so a loop
        around the room closes without drift. Faster, and stable on the synthetic test across
        seeds and focal-length guesses.
    incremental: COLMAP's classic mapper, adds frames one by one. Kept as a fallback.
    """

    camera_model: str = "SIMPLE_RADIAL"
    """One shared camera for all frames: a phone video has fixed intrinsics."""

    focal_length_factor: float = 0.8
    """Starting focal length, as a multiple of the longer image side. 0.8 is a phone main camera
    filming video (about 65 degrees across the long side). It does not need to be exact: the
    calibration passes below correct it."""

    max_calibration_passes: int = 3
    """How often mapping may run with improved intrinsics, if the first guess was far off (see `run_sfm`)."""

    reuse_live_lens: bool = True
    """Start from the lens (focal length, distortion) the live service's rough model found. The
    lens estimate below still runs, from there: the live model maps a bounded subset of the
    frames with few matches between them (live/mapper.py), and its lens was 1-4% off on the
    seminar demo room, enough for a second full pass."""

    lens_estimate_frames: int = 50
    """First estimate the lens with one quick mapping pass on about this many evenly spread
    frames, which saves the second full pass. 0 turns it off; it is skipped for
    scans with fewer than twice as many frames, where a full pass is cheap."""

    max_lens_deviation: float = 0.15
    """A lens estimate (or the live model's lens) whose focal length is further than this from the
    default guess (`focal_length_factor`) is not used. Phones' main cameras are within a few % of
    it, and global mapping does not recover from a start that far off; such an estimate went wrong."""

    lens_estimate_tracks_per_frame: int = 1000
    """The lens estimate keeps only the longest tracks, until each frame sees at least this many.
    On the demo rooms it then takes 6-15 s instead of 10-24 s and lands within 0.1% of the full
    mapping's focal length (5 rooms, 2 seeds). With 300 it was 2.5-9% off on one room: more than
    2%, so the full mapping ran twice more (60 s each). 0 keeps every track."""

    num_threads: int = -1
    """-1 uses all cores."""

    max_runtime_seconds: int = 15 * 60
    """Incremental mapper only: stop after this long. The baseline target is 20 min from upload to result."""

    max_mapped_frames: int = 300
    """Scans with more frames (a video split at 3 frames per second, a long live scan) are mapped
    from the sharpest frame of each of this many equal stretches. Retrieval matching grows about
    linearly with it (each frame's next 8 and 12 look-alikes: 2,414 pairs for 150 frames, 5,244
    for 300). With 150, the 5 and 7.4 minute videos of the ETH meeting room (Dec 2026, 721 and 760
    frames stored) were mapped from frames 2-3 s apart: one came out `incomplete` (147 of 150
    frames placed, then 88 dropped by `consistency.py` as a second, loosely linked part), the
    other with 115 of 150 frames and a scattered cloud. With 300 (about 1 s apart) both closed the
    loop around the room: 296 and 278 of 300 frames, 85k and 83k points; processing took 1.8x as
    long. Scans of up to 150 frames are not affected."""

    min_frames: int = 20
    """Fewer frames rarely cover a room. The scan is `incomplete` until it has this many."""

    min_registered_fraction: float = 0.5
    """Fail if COLMAP places fewer than this share of the keyframes. A model built from a small part
    of the video would make change detection report the rest of the room as missing."""

    consistency: ConsistencyOptions = field(default_factory=ConsistencyOptions)
    """Frames the rest of the model does not hold in place are dropped after mapping
    (consistency.py); they then count as not placed."""

    seed: int = 0

    extraction_batch: int = 16
    """Frames per feature extraction call, so progress can be reported while it runs."""


class ReconstructionError(RuntimeError):
    """COLMAP could not build a usable model.

    `status` is `incomplete` if more frames can fix it and `failed` if the scan has to be redone.
    `error` carries the code, message and hint shown to the user.
    """

    def __init__(self, status: Literal["incomplete", "failed"], code: str, message: str, hint: str):
        super().__init__(f"{message} {hint}")
        self.status = status
        self.error = ScanError(code=code, message=message, hint=hint)


def extract_features(database: Path, image_dir: Path, image_names: list[str], options: SfmOptions = SfmOptions()) -> None:
    """SIFT features of `image_names` into `database`. Can be called again as frames arrive.

    Images already in the database are skipped, and every image shares the first camera, so the
    live service can extract frame by frame while scanning and `run_sfm` reuses that work later.
    """
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = options.camera_model
    reader.default_focal_length_factor = options.focal_length_factor
    if database.exists():
        db = pycolmap.Database.open(database)
        cameras = db.read_all_cameras()
        db.close()
        if cameras:
            reader.existing_camera_id = cameras[0].camera_id

    extraction = pycolmap.FeatureExtractionOptions()
    extraction.num_threads = options.num_threads
    extraction.sift.max_num_features = options.max_num_features
    if options.feature_image_size:
        extraction.max_image_size = options.feature_image_size

    pycolmap.extract_features(
        database,
        image_dir,
        image_names=image_names,
        camera_mode=pycolmap.CameraMode.SINGLE,
        reader_options=reader,
        extraction_options=extraction,
    )


def match_features(database: Path, options: SfmOptions = SfmOptions(), image_names: list[str] | None = None) -> None:
    """Match the images in `database` (pairs chosen by `options.matching`). Pairs already matched,
    for example sequentially while scanning, are skipped. Retrieval matching needs `image_names`
    (in recording order) and matches only those images."""
    matching = pycolmap.FeatureMatchingOptions()
    matching.num_threads = options.num_threads
    if options.matching == "retrieval":
        if image_names is None:
            raise ValueError("retrieval matching needs the image names")
        pair_file = database.with_name("pairs.txt")
        pair_file.write_text("".join(f"{a} {b}\n" for a, b in frame_pairs(database, image_names, options.pairs)))
        pairing = pycolmap.ImportedPairingOptions()
        pairing.match_list_path = str(pair_file)
        pycolmap.match_image_pairs(database, matching_options=matching, pairing_options=pairing)
    elif options.matching == "exhaustive":
        pycolmap.match_exhaustive(database, matching_options=matching)
    else:
        pairing = pycolmap.SequentialPairingOptions()
        pairing.overlap = options.sequential_overlap
        pairing.quadratic_overlap = True  # also match frames 2, 4, 8, ... apart, to bridge gaps
        pycolmap.match_sequential(database, matching_options=matching, pairing_options=pairing)


def run_sfm(
    image_dir: Path,
    image_names: list[str],
    work_dir: Path,
    options: SfmOptions = SfmOptions(),
    progress: Progress | None = None,
    lens: pycolmap.Camera | None = None,
    sharpness: dict[str, float] | None = None,
) -> pycolmap.Reconstruction:
    """Feature extraction, matching, mapping and self-calibration.

    Reuses features and matches already in `work_dir/database.db` (from an earlier run on the same
    scan), so processing again after adding frames only does the new work. Other images in the
    database (frames an earlier run mapped but `image_names` leaves out) are never mapped, and with
    retrieval matching (the default) not matched either. The live service keeps its own database
    (`Scan.live_database`).

    Returns the largest reconstructed model. COLMAP may split a recording into several models when
    tracking is lost. We keep the one with the most registered frames.

    `lens` is an earlier estimate of the camera (from the live model, see `reuse_live_lens`) to
    start from. The lens is then estimated on a subset of the frames, the sharpest of each stretch
    if `sharpness` (frame name -> `frames.sharpness`) is given.
    """
    if len(image_names) < options.min_frames:
        raise ReconstructionError(
            "incomplete",
            "too_few_frames",
            f"The scan has {len(image_names)} frames, at least {options.min_frames} are needed.",
            "Keep filming: walk along every wall.",
        )
    pycolmap.set_random_seed(options.seed)
    database = work_dir / "database.db"
    sparse_dir = work_dir / "sparse"
    sparse_dir.mkdir(parents=True, exist_ok=True)

    total = len(image_names)
    log.info("extracting features from %d frames", total)
    for start in range(0, total, options.extraction_batch):
        if progress:
            progress.stage("features", f"Finding features: {start} of {total} frames", start, total)
        extract_features(database, image_dir, image_names[start : start + options.extraction_batch], options)
    log.info("matching features (%s)", options.matching)
    if progress:
        progress.stage("matching", "Matching the frames with each other")
    match_features(database, options, image_names)

    # Self-calibration. The mapper only finds the right focal length if it starts close to it: a
    # phone that mostly turns while filming gives it little to go on. If the result is far from
    # where it started, map again starting from the result, until it stops changing. Each full
    # pass costs as much as the first, so start as close as we can: from an estimate on a subset
    # of the frames, itself started from the live model's lens if there is one.
    if lens is not None and _set_lens(database, lens, options):
        log.info("starting from the live model's lens: focal length %.1f px", lens.mean_focal_length())
    if options.lens_estimate_frames and total >= 2 * options.lens_estimate_frames:
        _estimate_lens(database, image_dir, image_names, sparse_dir / "lens", options, progress, sharpness)

    def full_pass(calibration_pass: int) -> pycolmap.Reconstruction:
        if progress:
            message = "Placing the cameras" if calibration_pass == 1 else f"Correcting the lens and placing the cameras again (pass {calibration_pass})"
            progress.stage("mapping", message)  # how many passes it takes is only known at the end
        return _map(database, image_dir, sparse_dir / f"pass{calibration_pass}", total, options, progress, calibration_pass, image_names)

    try:
        best, passes = _calibrate(database, full_pass, options.max_calibration_passes, "full")
        placed = best.num_reg_images() / len(image_names)
    except ReconstructionError:
        if options.matching != "retrieval":
            raise
        placed, passes = 0.0, 0
    if options.matching == "retrieval" and placed < options.retry_exhaustive_below:
        log.warning("only %.0f%% of the frames placed with retrieval matching; matching every pair and mapping again", 100 * placed)
        if progress:
            progress.stage("matching", "Matching the remaining frame pairs")
        match_features(database, replace(options, matching="exhaustive"))
        done = passes  # the next passes write to new directories
        best, more = _calibrate(database, lambda p: full_pass(done + p), options.max_calibration_passes, "full")
        passes = done + more
    if progress:
        progress.mapping_passes = passes

    drop_detached(best, options.consistency)
    fraction = best.num_reg_images() / len(image_names)
    if fraction < options.min_registered_fraction:
        raise ReconstructionError(
            "incomplete",
            "partial_coverage",
            f"Only {fraction:.0%} of the frames could be placed in 3D.",
            "Film the parts where the camera lost track again: walk slowly, avoid quick turns, and "
            "keep some furniture or texture in view at all times.",
        )
    return best


def _calibrate(database: Path, run_pass, max_passes: int, label: str) -> tuple[pycolmap.Reconstruction, int]:
    """Run `run_pass(k)` for k = 1, 2, ... until the focal length moves by less than 2% in a pass.

    Every pass starts from the camera in the database and leaves its refined camera there, so the
    next pass, or the next stage, starts from the best estimate so far. Returns the last model and
    the number of passes.
    """
    for calibration_pass in range(1, max_passes + 1):
        db = pycolmap.Database.open(database)
        before = next(iter(db.read_all_cameras())).mean_focal_length()
        db.close()
        best = run_pass(calibration_pass)
        camera = best.cameras[next(iter(best.cameras))]
        after = camera.mean_focal_length()
        log.info("%s mapping pass %d: focal length %.1f -> %.1f px", label, calibration_pass, before, after)
        db = pycolmap.Database.open(database)
        db.update_camera(camera)
        db.close()
        if abs(after / before - 1) < 0.02:
            break
    return best, calibration_pass


def _plausible(camera: pycolmap.Camera, options: SfmOptions) -> bool:
    """Whether `camera`'s focal length is within `max_lens_deviation` of the default guess."""
    guess = options.focal_length_factor * max(camera.width, camera.height)
    return abs(camera.mean_focal_length() / guess - 1) <= options.max_lens_deviation


def _set_lens(database: Path, lens: pycolmap.Camera, options: SfmOptions) -> bool:
    """Put `lens`'s intrinsics on the scan's camera, if it is the same kind of camera at the same
    size and its focal length is plausible."""
    db = pycolmap.Database.open(database)
    try:
        camera = next(iter(db.read_all_cameras()))
        if (camera.model, camera.width, camera.height) != (lens.model, lens.width, lens.height):
            log.warning("live model camera does not match the scan's (%s), not reusing its lens", lens)
            return False
        if not _plausible(lens, options):
            log.warning("live model's focal length %.1f px is implausible, not reusing its lens", lens.mean_focal_length())
            return False
        camera.params = lens.params
        db.update_camera(camera)
        return True
    finally:
        db.close()


def _estimate_lens(database: Path, image_dir: Path, image_names: list[str], out_dir: Path, options: SfmOptions,
                   progress: Progress | None, sharpness: dict[str, float] | None = None) -> None:
    """One cheap mapping pass on a subset of the frames, leaving its lens in the database for the full
    mapping to start from. One pass is enough: it gets close (from 2% off to 0.1% on the test
    room), and the full mapping's own check still corrects the rest. Points are not added again
    at the end of this pass (retriangulation): only the lens is needed. If the pass fails, the
    full mapping starts from the default guess, as before.

    The subset is the sharpest frame of each stretch of k frames (every k-th frame without
    `sharpness`). Blurry frames make the estimate unstable: on the demo room with 40% blurred frames,
    every 2nd frame gave anything from 156 to 1,700 px (true 700) depending on the seed; the
    sharpest of each pair gave 699.7-700.0 px in 8 of 8 runs. An estimate that still lands far off
    is not used (`max_lens_deviation`)."""
    step = max(1, len(image_names) // options.lens_estimate_frames)
    count = -(-len(image_names) // step)
    scores = [sharpness.get(name, 0.0) for name in image_names] if sharpness else None
    subset = pick_sharpest(image_names, scores, count) if scores else image_names[::step]
    if progress:
        progress.stage("mapping", f"Estimating the lens on {len(subset)} frames", timer="lens")
    db = pycolmap.Database.open(database)
    before = next(iter(db.read_all_cameras())).mean_focal_length()
    db.close()
    try:
        model = _map(database, image_dir, out_dir, len(subset), options, progress, 0, subset, estimate_only=True)
    except ReconstructionError:
        log.warning("could not estimate the lens on %d frames; mapping all frames from the default guess", len(subset))
        return
    camera = model.cameras[next(iter(model.cameras))]
    log.info("lens estimate on %d frames: focal length %.1f -> %.1f px", len(subset), before, camera.mean_focal_length())
    if not _plausible(camera, options):
        log.warning("lens estimate %.1f px is implausible; mapping all frames from %.1f px instead", camera.mean_focal_length(), before)
        return
    db = pycolmap.Database.open(database)
    db.update_camera(camera)
    db.close()


def _map(
    database: Path,
    image_dir: Path,
    out_dir: Path,
    num_frames: int,
    options: SfmOptions,
    progress: Progress | None = None,
    calibration_pass: int = 1,
    image_names: list[str] | None = None,
    estimate_only: bool = False,
) -> pycolmap.Reconstruction:
    """Camera poses, 3D points and refined intrinsics, starting from the intrinsics in the database.
    Uses all images in the database, or only `image_names`. `estimate_only` skips the final
    retriangulation of the global mapper (for the lens estimate, which needs no complete points)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    log.info("mapping (%s)", options.mapper)
    if options.mapper == "global":
        mapping = pycolmap.GlobalPipelineOptions()
        mapping.num_threads = options.num_threads
        mapping.random_seed = options.seed
        if image_names:
            mapping.image_names = image_names
        mapping.mapper.skip_retriangulation = estimate_only
        if estimate_only and options.lens_estimate_tracks_per_frame:
            mapping.mapper.track_required_tracks_per_view = options.lens_estimate_tracks_per_frame
        models = _global_mapping(database, image_dir, out_dir, mapping, progress, calibration_pass)
    else:
        # Refining the focal length while frames are added one by one can bend the whole model,
        # so hold the intrinsics fixed and refine them once at the end, with every frame in place.
        mapping = pycolmap.IncrementalPipelineOptions()
        mapping.num_threads = options.num_threads
        mapping.max_runtime_seconds = options.max_runtime_seconds
        mapping.random_seed = options.seed
        mapping.ba_refine_focal_length = False
        mapping.ba_refine_extra_params = False
        if image_names:
            mapping.image_names = image_names
        models = pycolmap.incremental_mapping(database, image_dir, out_dir, options=mapping)
        if progress and models:  # no steps to report in between: one preview at the end
            progress.model(max(models.values(), key=lambda m: m.num_reg_images()), "points", calibration_pass)
    if not models:
        raise ReconstructionError(
            "failed",
            "no_reconstruction",
            "The room could not be reconstructed from these frames.",
            "Start a new scan: walk slowly, keep the camera moving sideways rather than only "
            "turning on the spot, and avoid blank walls.",
        )
    best = max(models.values(), key=lambda m: m.num_reg_images())
    log.info(
        "reconstructed %d models, kept one with %d/%d frames and %d points",
        len(models), best.num_reg_images(), num_frames, best.num_points3D(),
    )
    if options.mapper == "incremental":
        _refine_intrinsics(best)
    return best


# What the global mapper has just finished when it reports a model, and what it does next.
_GLOBAL_STEPS = [
    ("cameras", "Refining the model (bundle adjustment)"),
    ("refined", "Adding more points"),
    ("points", None),
]


def _global_mapping(
    database: Path,
    image_dir: Path,
    out_dir: Path,
    options: pycolmap.GlobalPipelineOptions,
    progress: Progress | None,
    calibration_pass: int,
) -> dict[int, pycolmap.Reconstruction]:
    """`pycolmap.global_mapping`, with a preview after each step of the mapper."""
    options.image_path = str(image_dir)  # for the point colours
    manager = pycolmap.ReconstructionManager()
    db = pycolmap.Database.open(database)
    try:
        pipeline = pycolmap.GlobalPipeline(options, db, manager)
        if progress:
            steps = iter(_GLOBAL_STEPS)

            def on_update() -> None:  # runs inside the mapper; Progress.model never raises
                source, message = next(steps, _GLOBAL_STEPS[-1])
                models = [manager.get(i) for i in range(manager.size())]
                if models:
                    progress.model(max(models, key=lambda m: m.num_reg_images()), source, calibration_pass, message)

            pipeline.add_callback(pycolmap.GlobalPipelineCallback.MODEL_UPDATE_CALLBACK, on_update)
        pipeline.run()
    finally:
        db.close()
    models = {}
    for i in range(manager.size()):
        model = manager.get(i)
        model.write(_mkdir(out_dir / str(i)))
        models[i] = model
    return models


def _mkdir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _refine_intrinsics(reconstruction: pycolmap.Reconstruction) -> None:
    """Global bundle adjustment that also refines focal length and distortion."""
    ba = pycolmap.BundleAdjustmentOptions()
    ba.refine_focal_length = True
    ba.refine_extra_params = True
    ba.print_summary = False
    ba.ceres.loss_function_type = pycolmap.LossFunctionType.CAUCHY  # robust to wrong matches
    pycolmap.bundle_adjustment(reconstruction, ba)
