"""WebXR pipeline (experimental): the phone tracks itself, so the server never estimates poses.

The classic pipeline (reconstruction/__init__.py) gets plain photos and has COLMAP work out where
each was taken: slow, and fragile on blank walls and blur. Here the phone runs WebXR (ARCore in
Chrome) and does everything that has to happen while filming; the server does what does not:

| Where  | Step | What |
|--------|------|------|
| phone  | tracking | WebXR pose of every camera frame, metric, gravity-aligned |
| phone  | keyframes | keep a frame when it shows something new (pose) and is sharp |
| phone  | guidance | room map from poses and depth, "film this next", no server round trip |
| phone  | upload | keyframe JPEG + pose + lens (+ depth) over plain HTTP (api/xr.py); with depth also depth-only frames between keyframes |
| server | `triangulate` | SIFT, matching only overlapping frames, points from the known poses |
| server | `triangulate.refine` | bundle adjustment against the phone's drift, back into metres; dropped if the depth maps disagree more with it (`check_correction`) |
| server | `calibrate` | the phone's distance-dependent depth bias measured against the triangulated points and taken out, if that predicts held-out points better (`depth_calibration`) |
| server | `depth` | the phone's depth maps fused into dense surface points (TSDF), each with a tier and an error |
| server | here | same outputs as the classic pipeline, plus `model_info.json` (metres) |

Files:

    capture.py      posed keyframes on disk (XrScan), WebXR → COLMAP axes
    pairs.py        which frames to match, from their poses
    triangulate.py  features, matching, triangulation with known poses, drift correction
    calibrate.py    the phone's depth checked against the triangulated points, its bias taken out
    depth.py        dense points from the phone's depth maps
    roommap.py      the phone's map of the room: cleaning the model, how much of it is covered
    simulate.py     WebXR tracking error and phone depth, for the tests

Outputs in the scan directory are those of `reconstruct_scan` (model/, points.ply,
room_model.json, cameras.json, photos/, preview/), so the viewer and the comparison
work unchanged, and `model_info.json` (`XrModelInfo`): the model is in metres, +y
up along gravity, centred on its median point. Unlike the classic pipeline's models, two scans of
the same room therefore differ only by a turn about the vertical and a shift, not by scale.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import pycolmap
from pydantic import BaseModel

from models import ProcessingProgress, ReconstructionResult, RoomModel, ScanError

from ..photos import PhotoOptions, write_photos
from ..pointcloud import Cloud, PointCloudOptions, _voxel_thin, extract_cloud
from ..preview import Progress
from .. import _write_ply
from ..sfm import ReconstructionError
from .capture import XrFrame, XrScan
from .calibrate import CalibrationOptions, calibrate
from .depth import DepthCloud, DepthFrame, DepthOptions, agreement, fuse_depth
from .roommap import RoomBounds, RoomMap, RoomOptions, bounds, clean
from .triangulate import TriangulationOptions, triangulate

__all__ = ["XrModelInfo", "XrOptions", "XrScan", "process_xr_scan", "reconstruct_xr_scan"]

log = logging.getLogger(__name__)

INFO_FILE = "model_info.json"

SPARSE_ERROR = 0.02
"""Metres: the standard error given to every triangulated (SIFT) point (tier 0, see
models.RoomModel.point_errors). Their reprojection error times their distance over the focal
length says 2-3 mm, but in the simulated test room (reconstruction/tests/test_xr.py) they are 2.1 cm
(median) off the true surfaces, more than the fused depth (0.9 cm): what is left of the phone's
drift after the correction, which the reprojection error cannot see."""

PREVIEW_MAX_DEPTH = 4.5
"""Metres: the first preview (`phone_points`) shows raw single-frame phone depth only this far.
Beyond it a single frame's depth is mostly noise; fusion (`DepthOptions.max_depth`, 6 m) averages
it out, and the fused model replaces the preview."""


@dataclass(frozen=True)
class XrOptions:
    triangulation: TriangulationOptions = field(default_factory=TriangulationOptions)
    depth: DepthOptions = field(default_factory=DepthOptions)
    points: PointCloudOptions = field(default_factory=lambda: PointCloudOptions(min_track_length=2, max_reprojection_error=3.0))
    """The triangulated points kept: looser than the classic pipeline's (3 frames, 2 px) since 8 Dec
    2026, as the poses come from the phone, not from these points. On the demo rooms the error of the
    model's points stayed the same (median and p90 within 0.1 cm); on real scans 6-30% more of them,
    3 times as many on a texture-poor lecture hall (HG E5), where most tracks are short."""
    photos: PhotoOptions = field(default_factory=PhotoOptions)
    min_frames: int = 15
    """The phone only keeps frames that show something new, so this is less than the classic 20."""
    min_points: int = 1000
    blur_ratio: float | None = 0.4
    """Frames whose phone sharpness is below this share of their neighbours' median are not used
    for features and colours (they blur the points and the colours); their depth is still fused
    (the phone shows what it uploaded as green). 0.5 until 8 Dec 2026, when the phone's own blur
    gate went from 0.55 to 0.4 of the recent median (keyframes.js). None: use every frame fully."""
    use_depth_frames: bool = True
    """Fuse the depth of the frames the phone sends between keyframes (meta `between`). False: they
    are left out, as if the phone had sent keyframes only (for A/B measurements on the same scan);
    blank-wall keyframes (depth-only, not between) stay."""
    max_depth_frames: int | None = 600
    """At most this many of the frames between keyframes are fused, picked evenly over time from
    those sent (consecutive ones, a quarter second apart, overlap almost entirely): fusion time grows
    with the frames (HG E5's depth, 321 / 642 / 963 frames: 41 / 74 / 98 s of CPU). The phone sends
    about 4 a second, so scans longer than about 2.5 minutes are thinned. None: all of them."""
    room: RoomOptions = field(default_factory=RoomOptions)
    calibration: CalibrationOptions | None = field(default_factory=CalibrationOptions)
    """Calibrate the phone's depth against the triangulated points before fusing it, if that
    predicts held-out points better (calibrate.py). None: fuse it as the phone measured it."""
    check_correction: bool = True
    """Drop the drift correction when the phone's depth maps agree with each other clearly better
    under WebXR's poses than under the corrected ones (`depth.agreement`): triangulate again from
    WebXR's poses as tracked. On a texture-poor lecture hall with repeating seats, bundle
    adjustment moved single keyframes by up to 1.8 m and 11 degrees, and the depth of those frames
    landed beside the room's surfaces and was dropped: holes."""
    correction_margin: float = 0.05
    """How much better WebXR's poses must agree (share of depth pixels) to replace the correction.
    Drift itself hardly shows in the measure (simulated rooms, three times the usual drift: 0.435
    corrected against 0.426 tracked), a correction gone wrong does (the lecture hall: 0.28 against
    0.37); five other phone scans were within 0.035 either way."""


class XrModelInfo(BaseModel):
    """What `model_info.json` says about a model from this pipeline (GET /api/xr/scans/{id}/info)."""

    pipeline: Literal["webxr"] = "webxr"
    method: Literal["combined", "triangulate"]
    """combined: triangulated points plus the phone's fused depth; triangulate: the phone sent no depth."""
    units: Literal["metres"] = "metres"
    up: str = "+y, along gravity (WebXR)"
    origin: list[float]
    """Where the model's origin is in the phone's WebXR world (the median point)."""
    num_frames: int
    num_registered: int
    """Frames that see at least one triangulated point."""
    num_sparse_points: int
    num_depth_points: int
    pose_correction_cm: float | None = None
    """How far drift correction moved the cameras from where WebXR put them (RMS, centimetres).
    None if no correction was made, or it was not kept (see `pose_check`)."""
    pose_check: dict | None = None
    """The depth check of the drift correction: `corrected` and `tracked` (share of depth pixels
    that agree between frames under each set of poses), `kept` (whether the correction stayed)."""
    extent: list[float]
    """Size of the model along x, y (height), z in metres (1st to 99th percentile of the points).
    The height is often short: phones look at the ceiling little."""
    seconds: dict[str, float]
    num_blurry: int = 0
    """Frames the phone measured as much blurrier than their neighbours: their depth is fused, their photo not used (`XrOptions.blur_ratio`)."""
    num_depth_only: int = 0
    """Depth-only frames (no features, see `XrFrame.depth_only`) whose depth was fused; included in `num_frames`."""
    num_depth_thinned: int = 0
    """Frames between keyframes left out to keep fusion time in bounds (`XrOptions.max_depth_frames`)."""
    depth_calibration: dict | None = None
    """How the phone's depth was calibrated against the triangulated points (calibrate.py):
    `applied` (only if it lowered the held-out error enough), `heldout_before` / `heldout_after`
    (median relative depth error at held-out points, None with too few), `observations`, `bands`
    ([measured depth in metres, factor] each, factor 1 within the tolerance). None without depth,
    triangulated points or `XrOptions.calibration`."""
    room: dict | None = None
    """From the phone's room map, if it sent one: `source` (planes or map), `floor_y`,
    `removed` (points outside the room), `coverage` (share of the walls the model has points on)."""
    phone: dict | None = None
    """The phone's own report of the session (xr/session.json), if it sent one."""


def process_xr_scan(scan_dir: Path, options: XrOptions = XrOptions(),
                    on_progress: Callable[[ProcessingProgress], None] | None = None) -> ReconstructionResult:
    """Like `reconstruction.process_scan`, for a scan recorded in the AR mode of New scan. Never raises."""
    scan = XrScan(scan_dir)
    num_frames = len(scan.scan.frame_names())
    try:
        model, info = reconstruct_xr_scan(scan, options, on_progress)
    except ReconstructionError as error:
        return ReconstructionResult(status=error.status, error=error.error, num_frames=num_frames)
    except Exception:
        log.exception("WebXR reconstruction of %s crashed", scan_dir)
        return ReconstructionResult(
            status="failed",
            num_frames=num_frames,
            error=ScanError(code="internal_error", message="Something went wrong on our side while building the 3D model.", hint="Try processing the scan again."),
        )
    # num_registered is what My scans and the viewer call the frames the model is "from": all the
    # frames placed and used (depth-only ones too, their depth is in it), not only those that see a
    # triangulated point (info.num_registered). Until 8 Dec 2026 it was those, e.g. "160 of 321
    # frames" for a lecture hall whose model was fused from all 321.
    return ReconstructionResult(status="ok", num_frames=num_frames, num_registered=info.num_frames, num_points=len(model.points))


def reconstruct_xr_scan(scan: XrScan, options: XrOptions = XrOptions(),
                        on_progress: Callable[[ProcessingProgress], None] | None = None,
                        progress: Progress | None = None) -> tuple[RoomModel, XrModelInfo]:
    """Build the model from the posed keyframes. Raises `ReconstructionError` like `reconstruct_scan`."""
    started = time.monotonic()
    progress = progress or Progress(scan.scan, on_progress)
    frames = [f for f in scan.frames() if f.tracking and (options.use_depth_frames or not f.between)]
    frames, num_thinned = _thin_between(frames, options.max_depth_frames)
    frames, num_blurry = _drop_blurry(frames, options)
    if len(frames) < options.min_frames:
        raise ReconstructionError(
            "incomplete", "too_few_frames",
            f"The scan has {len(frames)} tracked frames, at least {options.min_frames} are needed.",
            "Keep filming: follow the map until every wall is green.",
        )
    depths = {f.name: d for f in frames if (d := scan.load_depth(f)) is not None}
    features = [f for f in frames if not f.depth_only]  # blank views and frames between keyframes carry depth, no features
    cameras = features if len(features) >= 2 else frames  # the model's cameras (and photos): not the depth-only frames
    if depths:
        # Something to look at at once: the frames where the phone tracked them, and its depth as
        # points. Every later preview is fitted onto these cameras, so the view stays put.
        progress.stage("features", "Showing what the phone measured")
        progress.model(bare_model(cameras), "live", points=phone_points(scan, frames, depths, min(options.depth.max_depth, PREVIEW_MAX_DEPTH)))
    if len(features) < 2:
        progress.stage("mapping", "Placing the frames where the phone tracked them")
        model = bare_model(cameras)
    else:
        typical = {name: float(np.median(d[d > 0])) for name, d in depths.items() if (d > 0).any()}
        model = triangulate(features, scan.scan.frames_dir, scan.root, options.triangulation, progress, typical)
    correction = _pose_correction(model, frames) if options.triangulation.refine_rounds else None
    pose_check = None
    if depths and correction is not None and options.check_correction and len(features) >= 2:
        pose_check = _check_correction(model, frames, depths, options)
        if not pose_check["kept"]:
            log.warning("drift correction makes the depth maps agree less (%.3f vs %.3f as tracked): using WebXR's poses",
                        pose_check["corrected"], pose_check["tracked"])
            progress.stage("mapping", "Placing the points (camera positions as the phone tracked them)")
            model = triangulate(features, scan.scan.frames_dir, scan.root, replace(options.triangulation, refine_rounds=0), progress, typical)
            correction = None

    dense = None
    num_depth_only = 0
    depth_calibration = None
    if depths:
        num_depth_only = sum(1 for f in frames if f.depth_only and f.name in depths)
        progress.stage("mapping", f"Fusing the phone's depth from {len(depths)} frames", timer="depth")
        fusing = depth_frames(scan, model, frames, depths)
        if options.calibration is not None and model.num_points3D():
            calibrated, calibration = calibrate(model, fusing, options.calibration)
            depth_calibration = calibration.report()
            fusing = calibrated
        dense = fuse_depth(fusing, options.depth)

    progress.stage("finishing", "Cleaning up the model")
    sparse = _triangulated(extract_cloud(model, scan.scan.frames_dir, options.points)) if model.num_points3D() else None
    outline, room_info = _room_bounds(scan, options)
    if outline is not None:
        before = sum(len(c.xyz) for c in (sparse, dense) if c is not None)
        sparse, dense = (None if c is None else _keep(c, _inside(c, outline, options.room)) for c in (sparse, dense))
        room_info["removed"] = before - sum(len(c.xyz) for c in (sparse, dense) if c is not None)
    centre = _median(sparse, dense)
    model.transform(pycolmap.Sim3d(1.0, pycolmap.Rotation3d(), -centre))
    cloud = _combine(sparse, dense, centre, options.points.max_points)
    if len(cloud.xyz) < options.min_points:
        raise ReconstructionError(
            "failed", "no_reconstruction", "The room could not be reconstructed from these frames.",
            "Scan again: move slowly, and keep furniture, edges or posters in view.",
        )

    scan.scan.model_dir.mkdir(exist_ok=True)
    model.write(scan.scan.model_dir)
    _write_ply(scan.scan.points_path, cloud.xyz, cloud.rgb, cloud.normals, cloud.errors, cloud.tiers)
    room = RoomModel(points=[tuple(p) for p in cloud.xyz.tolist()], point_errors=cloud.errors.astype(np.float64).round(4).tolist(),
                     point_tiers=cloud.tiers.tolist())
    scan.scan.room_model_path.write_text(room.model_dump_json())
    write_photos(scan.scan, model, options.photos)
    progress.model(model, "final", cloud=cloud)
    if outline is not None:
        coverage = outline.coverage(cloud.xyz + centre, options.room)
        room_info["coverage"] = None if coverage is None else round(coverage, 3)
    seconds = progress.finish()
    info = XrModelInfo(
        method="combined" if depths else "triangulate",
        origin=[round(float(v), 4) for v in centre],
        num_frames=len(frames),
        num_registered=_registered(model),
        num_sparse_points=0 if sparse is None else len(sparse.xyz),
        num_depth_points=0 if dense is None else len(dense.xyz),
        pose_correction_cm=correction,
        pose_check=pose_check,
        extent=[round(float(v), 2) for v in np.percentile(cloud.xyz, 99, axis=0) - np.percentile(cloud.xyz, 1, axis=0)],
        seconds=seconds,
        num_blurry=num_blurry,
        num_depth_only=num_depth_only,
        num_depth_thinned=num_thinned,
        depth_calibration=depth_calibration,
        room=room_info,
        phone=scan.load_session(),
    )
    (scan.root / INFO_FILE).write_text(info.model_dump_json(indent=2))
    log.info("WebXR reconstruction done: %d points in %.0fs, seconds per stage %s", len(cloud.xyz), time.monotonic() - started, seconds)
    return room, info


def load_info(scan_dir: Path) -> XrModelInfo | None:
    path = Path(scan_dir) / INFO_FILE
    return XrModelInfo.model_validate_json(path.read_text()) if path.is_file() else None


def bare_model(frames: list[XrFrame]) -> pycolmap.Reconstruction:
    """Cameras and posed images without points: the frames where WebXR placed them."""
    model = pycolmap.Reconstruction()
    cameras: dict[tuple, int] = {}
    for image_id, frame in enumerate(frames, start=1):
        key = (*frame.focal, *frame.principal_point, frame.width, frame.height)
        if key not in cameras:
            camera = pycolmap.Camera(model="PINHOLE", width=frame.width, height=frame.height, params=[*frame.focal, *frame.principal_point], camera_id=len(cameras) + 1)
            model.add_camera_with_trivial_rig(camera)
            cameras[key] = camera.camera_id
        rotation, centre = frame.rotation, frame.centre
        pose = pycolmap.Rigid3d(pycolmap.Rotation3d(rotation.T), -rotation.T @ centre)
        model.add_image_with_trivial_frame(pycolmap.Image(name=frame.name, camera_id=cameras[key], image_id=image_id), pose)
    return model


def phone_points(scan: XrScan, frames: list[XrFrame], depths: dict[str, np.ndarray], max_depth: float,
                 every: int = 4, max_points: int = 60_000) -> tuple[np.ndarray, np.ndarray]:
    """The phone's depth as coloured points where WebXR placed each frame (no fusion, no drift
    correction): every `every`-th depth pixel, at most `max_points` in all. For the first preview of
    an AR scan, within a second of processing starting."""
    xyz, rgb = [], []
    for frame in frames:
        depth = depths.get(frame.name)
        if depth is None:
            continue
        h, w = depth.shape
        v, u = np.nonzero((depth[::every, ::every] > 0) & (depth[::every, ::every] <= max_depth))
        v, u = v * every, u * every
        px, py = (u + 0.5) * frame.width / w, (v + 0.5) * frame.height / h  # in the photo
        rays = np.stack([(px - frame.principal_point[0]) / frame.focal[0], (py - frame.principal_point[1]) / frame.focal[1], np.ones_like(px)], 1)
        xyz.append((rays * depth[v, u, None]) @ frame.rotation.T + frame.centre)
        photo = cv2.imread(str(scan.scan.frames_dir / frame.name), cv2.IMREAD_REDUCED_COLOR_4)
        if photo is None:
            rgb.append(np.full((len(px), 3), 160, np.uint8))
        else:
            ph, pw = photo.shape[:2]
            rgb.append(photo[np.clip((py * ph / frame.height).astype(int), 0, ph - 1), np.clip((px * pw / frame.width).astype(int), 0, pw - 1), ::-1])
    if not xyz:
        return np.zeros((0, 3)), np.zeros((0, 3), np.uint8)
    xyz, rgb = np.concatenate(xyz), np.concatenate(rgb)
    if len(xyz) > max_points:
        keep = np.random.default_rng(0).choice(len(xyz), max_points, replace=False)
        xyz, rgb = xyz[keep], rgb[keep]
    return xyz, rgb


def depth_frames(scan: XrScan, model: pycolmap.Reconstruction, frames: list[XrFrame], depths: dict[str, np.ndarray]) -> list[DepthFrame]:
    """The depth maps with the best pose there is for each (`depth_poses`) and their photos."""
    poses = depth_poses(model, frames)
    return [DepthFrame(frame, poses[frame.name], depths[frame.name], cv2.imread(str(scan.scan.frames_dir / frame.name)))
            for frame in frames if frame.name in depths]


def depth_poses(model: pycolmap.Reconstruction, frames: list[XrFrame]) -> dict[str, np.ndarray]:
    """World-from-camera (3 x 4) per frame: the model's (drift-corrected); for a frame the model
    does not have (a depth-only view), WebXR's with the correction of the frame nearest in time
    that it has (drift changes slowly along the walk); else WebXR's."""
    corrected = {i.name: i.cam_from_world().inverse().matrix() for i in model.images.values() if i.has_pose}
    by_name = {f.name: f for f in frames}
    anchors = sorted((by_name[name].time, name) for name in corrected if name in by_name)
    out = {}
    for frame in frames:
        if frame.name in corrected:
            pose = corrected[frame.name]
        elif anchors:
            _, name = min(anchors, key=lambda a: abs(a[0] - frame.time))
            pose = (_square(corrected[name]) @ np.linalg.inv(_square(by_name[name].world_from_camera)) @ _square(frame.world_from_camera))[:3]
        else:
            pose = frame.world_from_camera
        out[frame.name] = np.asarray(pose, dtype=np.float64)
    return out


def _check_correction(model: pycolmap.Reconstruction, frames: list[XrFrame], depths: dict[str, np.ndarray], options: XrOptions) -> dict:
    """Do the depth maps agree better under the corrected poses or under WebXR's? (`XrOptions.check_correction`)"""
    poses = depth_poses(model, frames)
    corrected = agreement([DepthFrame(f, poses[f.name], depths[f.name]) for f in frames if f.name in depths])
    tracked = agreement([DepthFrame(f, np.asarray(f.world_from_camera, dtype=np.float64), depths[f.name]) for f in frames if f.name in depths])
    kept = corrected is None or tracked is None or tracked <= corrected + options.correction_margin
    return {"corrected": None if corrected is None else round(corrected, 3), "tracked": None if tracked is None else round(tracked, 3), "kept": kept}


def _pose_correction(model: pycolmap.Reconstruction, frames: list[XrFrame]) -> float | None:
    """RMS distance (cm) between the corrected camera centres and WebXR's."""
    by_name = {f.name: f for f in frames}
    pairs = [(i.projection_center(), by_name[i.name].centre) for i in model.images.values() if i.has_pose and i.name in by_name]
    if not pairs:
        return None
    moved = np.array([a - b for a, b in pairs])
    return round(100 * float(np.sqrt(np.mean(np.sum(moved**2, axis=1)))), 2)


def _square(pose: np.ndarray) -> np.ndarray:
    """A 3 x 4 pose as 4 x 4."""
    return np.vstack([np.asarray(pose, dtype=np.float64)[:3], [0, 0, 0, 1]])


def _thin_between(frames: list[XrFrame], limit: int | None) -> tuple[list[XrFrame], int]:
    """The frames with at most `limit` of those between keyframes, evenly spread over their order
    (arrival, i.e. time), and how many were left out."""
    between = [i for i, f in enumerate(frames) if f.between]
    if limit is None or len(between) <= limit:
        return frames, 0
    keep = {between[i] for i in np.round(np.linspace(0, len(between) - 1, limit)).astype(int)}
    return [f for i, f in enumerate(frames) if not f.between or i in keep], len(between) - len(keep)


def _drop_blurry(frames: list[XrFrame], options: XrOptions) -> tuple[list[XrFrame], int]:
    """The frames, those the phone measured as much blurrier than the 10 scored frames around
    them turned into depth-only frames (their depth is fused, their photo not used), or left out
    if they have no depth; and how many were. Frames without a score are kept; so are all of them
    if too few would be left. A depth-only frame counts as without a score: a blank view has
    little texture, not blur, and the photo of a frame between keyframes only colours its depth."""
    scores = np.array([np.nan if f.sharpness is None or f.depth_only else f.sharpness for f in frames], dtype=np.float64)
    if options.blur_ratio is None or np.isnan(scores).all():
        return frames, 0
    scored = np.flatnonzero(~np.isnan(scores))
    keep = [True] * len(frames)
    for j, i in enumerate(scored):
        around = scores[scored[max(0, j - 5): j + 6]]
        keep[i] = scores[i] >= options.blur_ratio * np.median(around)
    kept = [f if k else replace(f, depth_only=True) for f, k in zip(frames, keep) if k or f.depth_size is not None]
    if sum(keep) < options.min_frames:
        return frames, 0
    return kept, len(keep) - sum(keep)


def _room_bounds(scan: XrScan, options: XrOptions) -> tuple[RoomBounds | None, dict | None]:
    """The room from the phone's map, and what model_info.json says about it."""
    if not scan.room_map_path.is_file():
        return None, None
    try:
        room_map = RoomMap.model_validate_json(scan.room_map_path.read_text())
    except ValueError:
        log.warning("unreadable room map in %s", scan.root)
        return None, None
    room = bounds(room_map, options.room)
    if room is None:
        return None, {"source": None, "note": "The map says too little to outline the room."}
    return room, {"source": room.source, "floor_y": None if room.floor_y is None else round(room.floor_y, 3)}


def _triangulated(cloud: Cloud) -> Cloud:
    """The triangulated points with their error (`SPARSE_ERROR`) and tier (core)."""
    return replace(cloud, errors=np.full(len(cloud.xyz), SPARSE_ERROR, np.float32), tiers=np.zeros(len(cloud.xyz), np.uint8))


def _inside(cloud: Cloud | DepthCloud, outline: RoomBounds, options: RoomOptions) -> np.ndarray:
    """Which points the room map keeps (`roommap.clean`). Whether the map is trusted is decided on
    the core points alone, as before the gap and last-resort tiers (xr/depth.py): those are often
    outside the room (seen through a window, or one frame's far depth), and with them the map would
    seem to remove too much. They are cut by the map either way."""
    core = cloud.tiers == 0
    keep = np.ones(len(cloud.xyz), bool)
    keep[core] = clean(cloud.xyz[core], outline, options)
    keep[~core] = outline.inside(cloud.xyz[~core], options)
    return keep


def _keep(cloud, mask: np.ndarray):
    return type(cloud)(cloud.xyz[mask], cloud.rgb[mask], cloud.normals[mask], cloud.errors[mask], cloud.tiers[mask])


def _median(sparse: Cloud | None, dense: DepthCloud | None) -> np.ndarray:
    parts = [c.xyz for c in (sparse, dense) if c is not None and len(c.xyz)]
    return np.median(np.concatenate(parts), axis=0) if parts else np.zeros(3)


def _combine(sparse: Cloud | None, dense: DepthCloud | None, centre: np.ndarray, max_points: int) -> Cloud:
    """Both point sets in one cloud, shifted by -centre, at most `max_points` (thinned evenly: one
    point per voxel, the first, so a triangulated point before a depth point, a core point before
    a gap or last-resort one; those fill only voxels without a core point)."""
    parts = [c for c in (sparse, dense) if c is not None and len(c.xyz)]
    if not parts:
        return Cloud(np.zeros((0, 3)), np.zeros((0, 3), np.uint8), np.zeros((0, 3), np.float32), np.zeros(0, np.float32), np.zeros(0, np.uint8))
    xyz = np.concatenate([c.xyz for c in parts]) - centre
    rgb = np.concatenate([c.rgb for c in parts]).astype(np.uint8)
    normals = np.concatenate([c.normals for c in parts]).astype(np.float32)
    errors = np.concatenate([c.errors for c in parts]).astype(np.float32)
    tiers = np.concatenate([c.tiers for c in parts]).astype(np.uint8)
    if len(xyz) > max_points:
        keep = _voxel_thin(xyz, max_points)
        xyz, rgb, normals, errors, tiers = xyz[keep], rgb[keep], normals[keep], errors[keep], tiers[keep]
    return Cloud(xyz, rgb, normals, errors, tiers)


def _registered(model: pycolmap.Reconstruction) -> int:
    return sum(1 for i in model.images.values() if i.has_pose and i.num_points3D > 0)
