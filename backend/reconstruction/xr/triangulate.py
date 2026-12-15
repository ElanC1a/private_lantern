"""3D points from frames whose camera poses are already known (from WebXR), without COLMAP's
pose estimation.

The classic pipeline (sfm.py) matches every frame with every other one and then has COLMAP work
out where each frame was taken and what the lens is: the slow and fragile part. With WebXR the
phone already knows both. So here:

1. `extract`: SIFT features, with the lens the phone reported (one COLMAP camera per distinct lens).
2. `pairs.overlapping_pairs`: match only frames that look at the same part of the room, judged
   from their poses (and depth). Far fewer pairs than every pair, loop closures included.
3. `posed_model` + `pycolmap.triangulate_points`: triangulate with the poses held fixed.
4. `refine` (optional): bundle adjustment with the poses free, to undo the tracking's drift,
   then the model is put back into WebXR's world (level from the phone's gravity, heading, scale
   and position fitted to the tracked path), so it stays in metres and upright. Then the points
   are triangulated again from the corrected poses.

The result is an ordinary COLMAP reconstruction with poses, a camera per lens and points with
tracks, so everything downstream (pointcloud.py, photos.py) runs on it
unchanged.
"""

import logging
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pycolmap

from ..preview import Progress, yaw_similarity
from .capture import XrFrame
from .pairs import PairOptions, overlapping_pairs

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TriangulationOptions:
    max_num_features: int = 4096
    pairs: PairOptions = field(default_factory=PairOptions)

    refine_rounds: int = 1
    """Bundle adjustment + re-triangulation rounds after the first triangulation. 0 keeps the
    WebXR poses exactly as tracked. A second round changed nothing on the demo rooms."""

    first_pass_tolerance: float = 4.0
    """In the first triangulation, accept observations this many times further off than COLMAP's
    defaults: with drifting poses, the end of a loop around the room sees the start a few pixels
    off, and only tracks that join both let bundle adjustment pull them together."""

    refine_focal_length: bool = True
    """Also refine the focal length in bundle adjustment. The phone's reported lens is close but
    not exact (Chrome derives it from the view's projection); with it 1% off, the drift-corrected
    points were 2.9 cm from the true surfaces (median) instead of 0.3 cm on the seminar room."""

    ba_max_iterations: int = 30
    """Bundle adjustment starts from good poses, so it converges in a few dozen steps; COLMAP's
    default of 100 only polishes for minutes."""

    triangulation_refinements: int = 1
    """Point-only bundle adjustment rounds inside each triangulation (COLMAP's default is 5)."""

    num_threads: int = -1
    """For feature extraction and triangulation (-1: all cores). Matching and bundle adjustment run
    on one thread whatever this says, so the result is the same every run (`triangulate`)."""
    seed: int = 0
    extraction_batch: int = 16


def triangulate(
    frames: list[XrFrame],
    image_dir: Path,
    work_dir: Path,
    options: TriangulationOptions = TriangulationOptions(),
    progress: Progress | None = None,
    depths: dict[str, float] | None = None,
) -> pycolmap.Reconstruction:
    """Points for `frames` (stored in `image_dir`), in WebXR's world (metres, +y up).

    Writes `work_dir/database.db` (features and matches) and `work_dir/sparse/xr*` (models).
    Features and matches already in it (from `extract` while the frames arrived, or an earlier
    run) are reused. `depths` gives a typical distance to what each frame shows (from its depth
    map), which makes the pair choice better; without it a room-sized default is used.
    """
    pycolmap.set_random_seed(options.seed)
    database = work_dir / "database.db"
    if not phone_lenses_only(database):
        database.unlink()  # cameras come from the phone: never reuse a self-calibrated one
    out = work_dir / "sparse"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)

    extract(database, image_dir, frames, options, progress)
    canonical_ids(database)
    if progress:
        progress.stage("matching", "Matching frames that see the same part of the room")
    pairs = overlapping_pairs(frames, options.pairs, depths)
    log.info("matching %d pairs of %d frames (every pair would be %d)", len(pairs), len(frames), len(frames) * (len(frames) - 1) // 2)
    pair_file = work_dir / "pairs.txt"
    pair_file.write_text("".join(f"{frames[i].name} {frames[j].name}\n" for i, j in pairs))
    matching = pycolmap.FeatureMatchingOptions()
    # One thread, whatever `num_threads` says. COLMAP 4 matches SIFT on the CPU through a FAISS
    # index per frame (k-means trained, approximate search); with several matching threads a few
    # pairs get 1-3 other matches from run to run (stuz2 f7bd1155: 5 of 25 runs at 4-8 threads,
    # up to 47 of 926 pairs; OMP_NUM_THREADS=1 did not prevent it), and those change the
    # triangulation and the drift correction. With one thread all 11 runs were the same; matching
    # takes about three times as long (f7bd1155 2.5 -> 8 s, fd9aba47 4 -> 12.5 s).
    matching.num_threads = 1
    pairing = pycolmap.ImportedPairingOptions()
    pairing.match_list_path = str(pair_file)
    verification = pycolmap.TwoViewGeometryOptions()
    verification.ransac.random_seed = options.seed  # -1: a different RANSAC sample, so other inliers, every run
    pycolmap.match_image_pairs(database, matching_options=matching, pairing_options=pairing, verification_options=verification)

    if progress:
        progress.stage("mapping", "Placing the points (camera positions come from the phone)")
    model = posed_model(database, frames)
    model = _triangulate(model, database, image_dir, out / "xr0", options, options.first_pass_tolerance if options.refine_rounds else 1.0)
    if progress:
        progress.model(model, "points")
    for round_ in range(1, options.refine_rounds + 1):
        if progress:
            progress.stage("mapping", f"Correcting the phone's drift (round {round_} of {options.refine_rounds})")
        refine(model, frames, options)
        model = _triangulate(model, database, image_dir, out / f"xr{round_}", options, 1.0)
        if progress:
            progress.model(model, "refined")
    return model


def phone_lenses_only(database: Path) -> bool:
    """Whether `database` holds only cameras made by `extract` (PINHOLE, the phone's lens), so its
    features can be reused. True if there is no database yet. Processing the scan with the classic
    pipeline instead leaves a self-calibrated camera, which must not be reused here."""
    if not database.exists():
        return True
    db = pycolmap.Database.open(database)
    try:
        return all(camera.model.name == "PINHOLE" for camera in db.read_all_cameras())
    finally:
        db.close()


def canonical_ids(database: Path) -> bool:
    """Number the database's images (and their frames) 1, 2, ... in the order of their names, in
    place; True if that changed anything.

    COLMAP numbers images in the order its extraction threads finish them, which differs from run
    to run, and the triangulation and bundle adjustment visit images, and so build tracks, in the
    order of their numbers: the same frames gave different points and a different drift correction
    each time (stuz2 f7bd1155: 17 to 109 cm). Matches and verified geometries name images by
    number, so if there are any and the numbers change, they are dropped (matching makes them
    again); after the first processing the numbers are already in order, and they are kept."""
    con = sqlite3.connect(database)
    try:
        rows = con.execute("SELECT image_id, name FROM images").fetchall()
    finally:
        con.close()
    new = {old: i for i, (old, _) in enumerate(sorted(rows, key=lambda r: r[1]), start=1)}
    if all(old == i for old, i in new.items()):
        return False
    renumber(database, new)
    return True


def renumber(database: Path, new: dict[int, int]) -> None:
    """Give the database's images the numbers `new` (old -> new, a permutation of the old ones), and
    each image's frame its image's number; drops all matches if there are any."""
    con = sqlite3.connect(database)
    try:
        with con:
            if con.execute("SELECT EXISTS (SELECT 1 FROM matches) OR EXISTS (SELECT 1 FROM two_view_geometries)").fetchone()[0]:
                log.info("renumbering the images: dropping the matches, they are made again")
                con.execute("DELETE FROM matches")
                con.execute("DELETE FROM two_view_geometries")
            # one frame per image (one camera per frame, as extraction makes them)
            frames = dict(con.execute("SELECT frame_id, data_id FROM frame_data WHERE sensor_type = 0").fetchall())
            frame_new = {f: new[image] for f, image in frames.items() if image in new}
            shift = max([*new, *new.values(), *frames]) + 1  # out of the way of both numberings while moving
            con.execute("CREATE TEMP TABLE renumber (old INTEGER PRIMARY KEY, new INTEGER NOT NULL)")
            con.execute("CREATE TEMP TABLE renumber_frames (old INTEGER PRIMARY KEY, new INTEGER NOT NULL)")
            con.executemany("INSERT INTO renumber VALUES (?, ?)", new.items())
            con.executemany("INSERT INTO renumber_frames VALUES (?, ?)", frame_new.items())
            camera = 0  # COLMAP's sensor type of a camera image
            for table, column, mapping, where in (
                ("images", "image_id", "renumber", ""), ("keypoints", "image_id", "renumber", ""),
                ("descriptors", "image_id", "renumber", ""), ("frame_data", "data_id", "renumber", f" AND sensor_type = {camera}"),
                ("pose_priors", "corr_data_id", "renumber", f" AND corr_sensor_type = {camera}"),
                ("frames", "frame_id", "renumber_frames", ""), ("frame_data", "frame_id", "renumber_frames", ""),
            ):
                con.execute(f"UPDATE {table} SET {column} = {column} + {shift} WHERE {column} IN (SELECT old FROM {mapping}){where}")
                con.execute(f"UPDATE {table} SET {column} = (SELECT new FROM {mapping} WHERE old = {column} - {shift}) "
                            f"WHERE {column} >= {shift}{where}")
    finally:
        con.close()


def _lens_key(width: int, height: int, params) -> tuple:
    return tuple(round(float(v) * 2) / 2 for v in params) + (width, height)


def extract(database: Path, image_dir: Path, frames: list[XrFrame], options: TriangulationOptions, progress: Progress | None) -> None:
    """SIFT features, with the phone's lens fixed: one PINHOLE camera per distinct lens.

    Frames already in `database` are skipped and a lens already there is reused, so this can be
    called again as frames arrive (see reconstruction/prepare.py) and processing only does the rest.
    """
    known: dict[tuple, int] = {}
    present: set[str] = set()
    if database.exists():
        db = pycolmap.Database.open(database)
        try:
            known = {_lens_key(c.width, c.height, c.params): c.camera_id for c in db.read_all_cameras()}
            present = {image.name for image in db.read_all_images()}
        finally:
            db.close()
    groups: dict[tuple, list[str]] = {}
    for frame in frames:
        if frame.name not in present:
            groups.setdefault(_lens_key(frame.width, frame.height, (*frame.focal, *frame.principal_point)), []).append(frame.name)
    total = sum(len(names) for names in groups.values())
    extraction = pycolmap.FeatureExtractionOptions()
    extraction.num_threads = options.num_threads
    extraction.sift.max_num_features = options.max_num_features
    done = 0
    for key, names in groups.items():
        reader = pycolmap.ImageReaderOptions()
        reader.camera_model = "PINHOLE"
        reader.camera_params = ",".join(str(v) for v in key[:4])
        if key in known:
            reader.existing_camera_id = known[key]
        for start in range(0, len(names), options.extraction_batch):
            if progress:
                progress.stage("features", f"Finding features: {done} of {total} frames", done, total)
            batch = names[start : start + options.extraction_batch]
            pycolmap.extract_features(database, image_dir, image_names=batch, camera_mode=pycolmap.CameraMode.SINGLE,
                                      reader_options=reader, extraction_options=extraction)
            done += len(batch)
            if key not in known:  # the first batch made this lens's camera: later batches share it
                db = pycolmap.Database.open(database)
                try:
                    known[key] = db.read_image_with_name(batch[0]).camera_id
                finally:
                    db.close()
                reader.existing_camera_id = known[key]


def posed_model(database: Path, frames: list[XrFrame]) -> pycolmap.Reconstruction:
    """A reconstruction holding the database's cameras and images, placed where WebXR put them, and no points."""
    by_name = {f.name: f for f in frames}
    model = pycolmap.Reconstruction()
    db = pycolmap.Database.open(database)
    try:
        for camera in db.read_all_cameras():
            model.add_camera_with_trivial_rig(camera)
        for image in db.read_all_images():
            frame = by_name.get(image.name)
            if frame is None:
                continue
            keypoints = db.read_keypoints(image.image_id)[:, :2].astype(np.float64)
            posed = pycolmap.Image(name=image.name, keypoints=keypoints, camera_id=image.camera_id, image_id=image.image_id)
            model.add_image_with_trivial_frame(posed, _cam_from_world(frame.world_from_camera))
    finally:
        db.close()
    return model


def refine(model: pycolmap.Reconstruction, frames: list[XrFrame], options: TriangulationOptions) -> None:
    """Bundle adjustment with free poses, then back into WebXR's world (in place).

    Bundle adjustment alone leaves the model floating (any shift, turn and scale fits the images
    equally well). WebXR knows two things about that very well: which way is down in every frame
    (gravity, from the accelerometer) and, on average over the walk, positions and distances in
    metres. So the refined model is first levelled so the cameras' down directions match the
    phone's, then turned about the vertical, scaled and shifted onto the tracked path.
    """
    ba = pycolmap.BundleAdjustmentOptions()
    ba.refine_focal_length = options.refine_focal_length
    ba.refine_principal_point = False
    ba.refine_extra_params = False
    ba.print_summary = False
    ba.ceres.solver_options.num_threads = 1  # threads add up the normal equations in a varying order (see `_triangulate`)
    ba.ceres.loss_function_type = pycolmap.LossFunctionType.CAUCHY  # wrong matches, first-pass loop tracks
    ba.ceres.solver_options.max_num_iterations = options.ba_max_iterations
    ba.ceres.solver_options.function_tolerance = 1e-6
    pycolmap.bundle_adjustment(model, ba)

    by_name = {f.name: f for f in frames}
    images = [i for i in model.images.values() if i.has_pose and i.name in by_name]
    # The turn that best maps every camera's axes onto the phone's: tilt from gravity, which the
    # phone measures well in every frame, and a first heading, refined on the path below.
    axes_model = np.concatenate([i.cam_from_world().inverse().rotation.matrix().T for i in images])
    axes_xr = np.concatenate([by_name[i.name].rotation.T for i in images])
    level = _rotation_fit(axes_model, axes_xr)
    model.transform(pycolmap.Sim3d(1.0, pycolmap.Rotation3d(level), np.zeros(3)))

    centres = np.array([i.projection_center() for i in images])
    tracked = np.array([by_name[i.name].centre for i in images])
    scale, rotation, shift = yaw_similarity(centres, tracked)
    model.transform(pycolmap.Sim3d(scale, pycolmap.Rotation3d(rotation), shift))
    log.info("refined poses: scale %.4f, levelled by %.2f deg", scale, np.degrees(np.arccos(np.clip((np.trace(level) - 1) / 2, -1, 1))))


def _triangulate(model: pycolmap.Reconstruction, database: Path, image_dir: Path, out: Path, options: TriangulationOptions, tolerance: float) -> pycolmap.Reconstruction:
    """Fresh points for the poses in `model` (which stay as they are)."""
    out.mkdir(parents=True, exist_ok=True)
    pipeline = pycolmap.IncrementalPipelineOptions()
    pipeline.num_threads = options.num_threads
    pipeline.random_seed = pipeline.mapper.random_seed = pipeline.triangulation.random_seed = options.seed
    # Ceres with several threads sums in the order the threads finish: the same problem solves to
    # slightly different poses each run (stuz2 f7bd1155's drift correction, the same input: 3 runs
    # at 4 and 8 threads gave 3 results, 2 on one thread the same one), and the next triangulation
    # turns that into other tracks. COLMAP goes multi-threaded from 50k residuals (larger scans);
    # the problems here take well under a second on one thread.
    pipeline.ba_min_num_residuals_for_cpu_multi_threading = 2**31 - 1
    pipeline.ba_refine_focal_length = False
    pipeline.ba_refine_principal_point = False
    pipeline.ba_refine_extra_params = False
    pipeline.ba_global_max_refinements = options.triangulation_refinements
    if tolerance != 1.0:
        tri = pipeline.triangulation
        tri.create_max_angle_error *= tolerance
        tri.continue_max_angle_error *= tolerance
        tri.merge_max_reproj_error *= tolerance
        tri.complete_max_reproj_error *= tolerance
        pipeline.mapper.filter_max_reproj_error *= tolerance
    result = pycolmap.triangulate_points(model, database, image_dir, out, clear_points=True, options=pipeline, refine_intrinsics=False)
    log.info("triangulated %d points in %d frames", result.num_points3D(), result.num_reg_images())
    return result


def _cam_from_world(world_from_camera: np.ndarray) -> pycolmap.Rigid3d:
    rotation = world_from_camera[:, :3]
    return pycolmap.Rigid3d(pycolmap.Rotation3d(rotation.T), -rotation.T @ world_from_camera[:, 3])


def _rotation_fit(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Rotation R minimising |dst - R src| over unit vectors (Kabsch, no shift)."""
    u, _, vt = np.linalg.svd(dst.T @ src)
    sign = np.diag([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    return u @ sign @ vt
