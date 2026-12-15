"""Incremental COLMAP work while the user scans: features, matches, a rough sparse model, and the
pose of every new frame in it.

Works in its own database, `live/live.db` in the scan directory, on SIFT features of the frames
downscaled to 640 px: twice as fast per frame as the full frame, with plenty of matches left.
`process_scan` extracts full-size features into the scan's `database.db` itself and only takes the
rough model's lens as a starting point. Everything in `live/` is scratch.

Two speeds, so the structure overlay on the phone can follow the camera:

- Every frame (`localize`, a few ms after its features are matched): place the frame in the
  current rough model by matching its keypoints to 3D points that recent frames see, then solving
  for the camera pose (PnP + RANSAC). Then triangulate its other matches with the frames placed
  just before it, like visual odometry: the new points let the next frames be placed even when the
  camera turns towards parts the model has not seen, and they reach the phone right away.
- Every `map_every` frames: rebuild the rough model with global mapping, in a background thread
  on a snapshot of the database, so localisation never waits for it.

The work per frame does not grow with the scan: each step extracts and matches only its new frames
(with a fixed list of partners, see `_partners`), and a rebuild maps at most `max_mapped_frames`
frames (spread over the scan, plus the newest ones), on part of the cores. So the tenth minute of a
scan gets feedback as fast as the first. `python -m live.benchmark` measures it.
"""

import os

import logging
import shutil
import sqlite3
import threading
from dataclasses import dataclass, field

import numpy as np
import pycolmap

from reconstruction.pointcloud import upright_transform
from reconstruction.scan import Scan
from reconstruction.sfm import SfmOptions, extract_features

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MapperOptions:
    sfm: SfmOptions = field(default_factory=lambda: SfmOptions(feature_image_size=640))
    """Feature extraction settings. 640 px: SIFT 0.3 s instead of 0.6 s per 960 px frame (one core
    per frame), matching 0.10 s instead of 0.15 s, still hundreds of inliers between neighbours."""

    match_window: int = 5
    """Each new frame is matched with this many frames before it, and with the frames 8, 16, 32, ...
    before it (bridges gaps, and keeps the frames a rebuild maps connected, see `_subset`)."""

    max_mapped_frames: int = 60
    """A rebuild maps at most this many frames: every 2nd, 4th, 8th, ... of the scan (as few as
    needed) plus the `recent_frames` newest. Mapping all of them grows with the scan; the overlay
    needs the shape of the room, not every frame in it."""

    recent_frames: int = 10
    """Always in a rebuild: the frames the next ones are placed against."""

    rebuild_threads: int | None = None
    """Threads for a rebuild; None: half the cores, so the per-frame work keeps the other half."""

    rebuild_tracks_per_frame: int = 300
    """A rebuild places the cameras from the longest tracks only, until each frame sees at least
    this many, then adds the other points (retriangulation). Without the last step the model has
    too few points to place the next frames well (frames drifted 2-4x further on the synthetic
    test). 0 uses every track."""

    map_every: int = 10
    """Rebuild the rough model after this many new frames (or as soon as the last rebuild is done)."""

    min_frames_to_map: int = 10

    background_mapping: bool = True
    """Rebuild in a thread on a database snapshot. Off: rebuild inside `update` (simpler to test)."""

    tracking_window: int = 3
    """A new frame counts as tracked if it matches one of this many frames before it..."""

    min_tracking_inliers: int = 30
    """...with at least this many geometrically verified matches."""

    localization_window: int = 10
    """Earlier frames whose 2D-3D links a new frame may borrow (only those it was matched with)."""

    min_localization_inliers: int = 15
    """Fewer RANSAC inliers than this and the pose is not trusted."""

    triangulation_partners: int = 2
    """Triangulate a placed frame's new matches with this many of the placed frames before it."""

    min_triangulation_angle: float = 2.0
    """Degrees between the two viewing rays. Smaller angles give unreliable depth."""

    max_reprojection_error: float = 3.0
    """Pixels, in both frames, for a new point to be kept."""

    max_structure_points: int = 3000
    """Points of the rough model sent to the phone for the structure overlay. A sample: enough to
    show the shape of the room, small enough to send every rebuild (about 100 kB of JSON)."""


@dataclass(frozen=True)
class CameraView:
    """Where one frame was taken, in COLMAP's camera convention (x right, y down, z forward)."""

    name: str
    cam_from_world: list[list[float]]
    """3 x 4: p_cam = R @ p_world + t."""
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float


@dataclass(frozen=True)
class SparseStructure:
    """What the phone needs to draw the rough model, in the upright frame (+y up)."""

    points: list[tuple[float, float, float]]
    colors: list[tuple[int, int, int]]
    cameras: list[tuple[float, float, float]]
    """Centres of the registered frames, in recording order."""
    latest: CameraView | None
    """The most recent registered frame: the overlay is drawn from its viewpoint until `localize`
    places a newer one."""


@dataclass(frozen=True)
class SparseSummary:
    version: int
    """Counts rebuilds. Poses from `localize` are in the frame of the model with the same version."""
    frames: int
    """Frames analysed when the model was built."""
    mapped: int
    """Of those, the frames the model was built from (see `MapperOptions.max_mapped_frames`)."""
    registered: int
    points: int
    yaws: list[float]
    """Viewing direction of every registered frame around the vertical axis, in degrees, relative
    to the first registered frame."""
    structure: SparseStructure | None = None


@dataclass(frozen=True)
class Localization:
    version: int
    """Of the model the pose is in."""
    view: CameraView
    inliers: int
    new_points: list[tuple[float, float, float]] = field(default_factory=list)
    """Points triangulated from this frame, in the same frame as the pose."""


class _Model:
    """The rough reconstruction, grown by the frames placed (and points triangulated) since."""

    def __init__(self, reconstruction: pycolmap.Reconstruction, summary: SparseSummary):
        self.reconstruction = reconstruction
        self.summary = summary
        self.camera = reconstruction.cameras[next(iter(reconstruction.cameras))]
        self.xyz: dict[int, np.ndarray] = {point_id: point.xyz for point_id, point in reconstruction.points3D.items()}
        self.next_point_id = max(self.xyz, default=0) + 1
        self.links: dict[str, dict[int, int]] = {}
        """frame name -> {keypoint index: 3D point id}"""
        self.poses: dict[str, np.ndarray] = {}
        """frame name -> 3 x 4 cam_from_world"""
        self.caught_up = False
        """Whether the frames analysed while it was built are placed in it (`LiveMapper.catch_up`)."""
        for image in reconstruction.images.values():
            if image.has_pose:
                self.links[image.name] = {i: p.point3D_id for i, p in enumerate(image.points2D) if p.has_point3D()}
                self.poses[image.name] = image.cam_from_world().matrix()


class LiveMapper:
    """`update`, `localize` and `is_tracked` must be called from one thread at a time (the session
    makes sure of that); the background rebuild only touches its own snapshot."""

    def __init__(self, scan: Scan, options: MapperOptions = MapperOptions()):
        self.scan = scan
        self.options = options
        self._model: _Model | None = None
        self._mapped_frames = 0
        self._version = 0
        self._thread: threading.Thread | None = None
        self._extracted: set[str] = set()

    @property
    def sparse(self) -> SparseSummary | None:
        model = self._model
        return model.summary if model else None

    @property
    def mapping(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def update(self, names: list[str], force_map: bool = False) -> None:
        """Extract and match the frames in `names` that are not in the database yet, and start a
        rebuild of the rough model if enough new frames came in. `force_map` waits for any running
        rebuild and then rebuilds over every frame before returning."""
        new = [name for name in names if name not in self._extracted]
        if new:
            self.scan.live_dir.mkdir(parents=True, exist_ok=True)
            extract_features(self.scan.live_database, self.scan.frames_dir, new, self.options.sfm)
            self._extracted.update(new)
            self._match(names, new)
        if len(names) < self.options.min_frames_to_map:
            return
        subset = _subset(names, self.options.max_mapped_frames, self.options.recent_frames)
        if force_map:
            self.wait()
            self._rebuild(len(names), subset, None, True)
        elif len(names) - self._mapped_frames >= self.options.map_every and not self.mapping:
            self._mapped_frames = len(names)
            if self.options.background_mapping:
                snapshot = self.scan.live_dir / "snapshot.db"
                _copy_database(self.scan.live_database, snapshot)
                self._thread = threading.Thread(target=self._rebuild, args=(len(names), subset, snapshot), daemon=True)
                self._thread.start()
            else:
                self._rebuild(len(names), subset)

    def _match(self, names: list[str], new: list[str]) -> None:
        """Match each new frame with its partners among the frames before it (pairs already
        matched are skipped by COLMAP)."""
        index = {name: i for i, name in enumerate(names)}
        pairs = [(names[j], name) for name in new for j in _partners(index[name], self.options.match_window)]
        if not pairs:
            return
        pair_file = self.scan.live_dir / "pairs.txt"
        pair_file.parent.mkdir(parents=True, exist_ok=True)
        pair_file.write_text("".join(f"{a} {b}\n" for a, b in pairs))
        matching = pycolmap.FeatureMatchingOptions()
        matching.num_threads = self.options.sfm.num_threads
        pairing = pycolmap.ImportedPairingOptions()
        pairing.match_list_path = str(pair_file)
        pycolmap.match_image_pairs(self.scan.live_database, matching_options=matching, pairing_options=pairing)

    def wait(self) -> None:
        """Until no rebuild runs. Call before anything else uses the scan's COLMAP files."""
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def catch_up(self, names: list[str]) -> None:
        """Once per rebuild: place the frames analysed while it ran (`names` after the ones it was
        built from) in the new model, oldest first. Without this, the newest frames in a fresh
        model are already behind the camera, and the next frames have nothing placed to borrow
        3D points from. 10-50 ms per frame, a rebuild's worth of frames."""
        model = self._model
        if model is None or model.caught_up:
            return
        model.caught_up = True
        for k in range(model.summary.frames, len(names)):
            self.localize(names[k], names[:k])

    def localize(self, name: str, previous: list[str]) -> Localization | None:
        """Place frame `name` in the current rough model, from the 3D points its matches with
        earlier placed frames see (the last `localization_window` frames and the ones further back
        it was matched with, see `_partners`), then triangulate its remaining matches. None if
        there is no model yet or too little support."""
        model = self._model
        if model is None:
            return None
        image = model.reconstruction.find_image_with_name(name)
        if image is not None and image.has_pose:  # already in the model
            return Localization(model.summary.version, _view(model.reconstruction, image, image.cam_from_world()), len(model.links[name]))

        db = pycolmap.Database.open(self.scan.live_database)
        try:
            new = db.read_image_with_name(name)
            if new is None:
                return None
            keypoints = db.read_keypoints(new.image_id)[:, :2].astype(np.float64)
            observed: dict[int, int] = {}  # 3D point id -> keypoint index in the new frame
            partners = []  # placed frames the new one was matched with: (name, image id, matches)
            n = len(previous)
            candidates = sorted(set(range(max(0, n - self.options.localization_window), n)) | set(_partners(n, self.options.match_window)))
            for other_name in (previous[k] for k in candidates):  # oldest first: the last ones triangulate
                links = model.links.get(other_name)
                other = db.read_image_with_name(other_name) if links is not None else None
                if other is None or not db.exists_two_view_geometry(new.image_id, other.image_id):
                    continue
                matches = db.read_two_view_geometry(new.image_id, other.image_id).inlier_matches
                partners.append((other_name, other.image_id, matches))
                for i, j in matches:
                    if (point_id := links.get(int(j))) is not None:
                        observed.setdefault(point_id, int(i))
            if len(observed) < self.options.min_localization_inliers:
                return None

            point_ids = list(observed)
            indices = np.array([observed[p] for p in point_ids])
            xyz = np.array([model.xyz[p] for p in point_ids])
            result = pycolmap.estimate_and_refine_absolute_pose(keypoints[indices], xyz, model.camera)
            if result is None or result["num_inliers"] < self.options.min_localization_inliers:
                return None
            inliers = np.flatnonzero(np.asarray(result["inlier_mask"], dtype=bool))
            links = {int(indices[k]): point_ids[k] for k in inliers}
            pose = result["cam_from_world"].matrix()
            model.links[name], model.poses[name] = links, pose

            new_points = []
            for other_name, other_id, matches in partners[-self.options.triangulation_partners :]:
                other_keypoints = db.read_keypoints(other_id)[:, :2].astype(np.float64)
                new_points += self._triangulate(model, name, keypoints, other_name, other_keypoints, matches)
        finally:
            db.close()
        view = _view(model.reconstruction, None, result["cam_from_world"], name=name)
        return Localization(model.summary.version, view, len(inliers), [tuple(round(float(v), 3) for v in p) for p in new_points])

    def _triangulate(self, model: _Model, name: str, keypoints: np.ndarray, other_name: str,
                     other_keypoints: np.ndarray, matches: np.ndarray) -> list[np.ndarray]:
        """New 3D points from the matches of two placed frames that neither links to a point yet."""
        links, other_links = model.links[name], model.links[other_name]
        fresh = np.array([i not in links and j not in other_links for i, j in matches], dtype=bool)
        if not fresh.any():
            return []
        i, j = matches[fresh, 0], matches[fresh, 1]
        first, second = model.poses[name], model.poses[other_name]
        rays = model.camera.cam_from_img(keypoints[i])
        other_rays = model.camera.cam_from_img(other_keypoints[j])
        points = _triangulate_pairs(first, second, rays, other_rays)

        # Keep points in front of both cameras, seen from different enough angles, that reproject well.
        keep = np.ones(len(points), dtype=bool)
        directions = []
        for pose, observed in ((first, rays), (second, other_rays)):
            local = points @ pose[:, :3].T + pose[:, 3]
            keep &= local[:, 2] > 1e-6
            projected = local[:, :2] / np.where(np.abs(local[:, 2:]) > 1e-9, local[:, 2:], 1e-9)
            error = np.linalg.norm(projected - observed, axis=1) * model.camera.mean_focal_length()
            keep &= error < self.options.max_reprojection_error
            centre = -pose[:, :3].T @ pose[:, 3]
            directions.append((points - centre) / np.linalg.norm(points - centre, axis=1, keepdims=True))
        angle = np.degrees(np.arccos(np.clip(np.sum(directions[0] * directions[1], axis=1), -1, 1)))
        keep &= angle > self.options.min_triangulation_angle

        added = []
        for k in np.flatnonzero(keep):
            point_id = model.next_point_id
            model.next_point_id += 1
            model.xyz[point_id] = points[k]
            links[int(i[k])] = point_id
            other_links[int(j[k])] = point_id
            added.append(points[k])
        return added

    def is_tracked(self, name: str, previous: list[str]) -> bool:
        """Whether frame `name` matches one of the frames just before it. A cheap per-frame signal
        that the user moved too fast or pointed the camera at a blank wall."""
        if not previous:
            return True
        db = pycolmap.Database.open(self.scan.live_database)
        try:
            image = db.read_image_with_name(name)
            if image is None:
                return False
            for other_name in previous[-self.options.tracking_window :]:
                other = db.read_image_with_name(other_name)
                if other is None or not db.exists_two_view_geometry(image.image_id, other.image_id):
                    continue
                geometry = db.read_two_view_geometry(image.image_id, other.image_id)
                if len(geometry.inlier_matches) >= self.options.min_tracking_inliers:
                    return True
            return False
        finally:
            db.close()

    def _rebuild(self, num_frames: int, subset: list[str], database=None, final: bool = False) -> None:
        try:
            model = self._map(num_frames, database or self.scan.live_database, subset, final)
        except Exception:  # keep the previous model; the next rebuild may work
            log.exception("rebuilding the rough model of %s failed", self.scan.root)
            return
        if model is not None:
            self._model = model  # one reference swap: readers see the old or the new model

    def _map(self, num_frames: int, database, subset: list[str], final: bool = False) -> _Model | None:
        out = self.scan.live_dir / "sparse"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        mapping = pycolmap.GlobalPipelineOptions()
        # The last rebuild (Finish) has every core: no frames are analysed after it.
        mapping.num_threads = self.options.sfm.num_threads if final else self.options.rebuild_threads or max(1, (os.cpu_count() or 2) // 2)
        mapping.image_names = subset
        if self.options.rebuild_tracks_per_frame:
            mapping.mapper.track_required_tracks_per_view = self.options.rebuild_tracks_per_frame
        models = pycolmap.global_mapping(database, self.scan.frames_dir, out, options=mapping)
        if not models:
            return None
        best = max(models.values(), key=lambda m: m.num_reg_images())
        best.transform(upright_transform(best))
        self._version += 1
        summary = SparseSummary(
            version=self._version,
            frames=num_frames,
            mapped=len(subset),
            registered=best.num_reg_images(),
            points=best.num_points3D(),
            yaws=_yaws(best),
            structure=_structure(best, self.options.max_structure_points),
        )
        return _Model(best, summary)


def _partners(i: int, window: int) -> list[int]:
    """Indices of the earlier frames frame `i` is matched with: the `window` before it, and those
    8, 16, 32, ... before it (powers of two past the window). About log2 of the scan's length."""
    partners = list(range(max(0, i - window), i))
    step = 1
    while step <= window:
        step *= 2
    while i - step >= 0:
        partners.append(i - step)
        step *= 2
    return partners


def _subset(names: list[str], max_frames: int, recent: int) -> list[str]:
    """The frames a rebuild maps: the `recent` newest, and before them every s-th frame counting
    back from them, s the smallest power of two that keeps the total within `max_frames`. Frames
    a power of two apart were matched (see `_partners`), so the subset stays connected."""
    if len(names) <= max_frames:
        return list(names)
    first_recent = len(names) - recent
    step = 1
    while first_recent // step > max_frames - recent:
        step *= 2
    return [names[i] for i in range(first_recent - step, -1, -step)][::-1] + names[first_recent:]


def _triangulate_pairs(first: np.ndarray, second: np.ndarray, rays: np.ndarray, other_rays: np.ndarray) -> np.ndarray:
    """Linear (DLT) triangulation of N point pairs, from two 3 x 4 cam_from_world matrices and the
    normalised image coordinates of each point in both cameras."""
    a = np.stack(
        [
            rays[:, :1] * first[2] - first[0],
            rays[:, 1:] * first[2] - first[1],
            other_rays[:, :1] * second[2] - second[0],
            other_rays[:, 1:] * second[2] - second[1],
        ],
        axis=1,
    )
    homogeneous = np.linalg.svd(a)[2][:, -1]
    w = homogeneous[:, 3:]
    return homogeneous[:, :3] / np.where(np.abs(w) > 1e-12, w, 1e-12)


def _copy_database(source, target) -> None:
    """A consistent copy, even if SQLite keeps part of the data in its journal."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    src.close()
    dst.close()


def _yaws(reconstruction: pycolmap.Reconstruction) -> list[float]:
    """Yaw of each registered camera's viewing direction in an upright (+y up) model."""
    images = sorted((i for i in reconstruction.images.values() if i.has_pose), key=lambda i: i.name)
    yaws = []
    for image in images:
        forward = image.cam_from_world().inverse().rotation.matrix() @ np.array([0.0, 0.0, 1.0])
        yaws.append(float(np.degrees(np.arctan2(forward[0], forward[2]))))
    return [(yaw - yaws[0]) % 360 for yaw in yaws]


def _view(reconstruction: pycolmap.Reconstruction, image, cam_from_world, name: str | None = None) -> CameraView:
    camera = reconstruction.cameras[image.camera_id] if image is not None else reconstruction.cameras[next(iter(reconstruction.cameras))]
    return CameraView(
        name=name or image.name,
        cam_from_world=np.round(cam_from_world.matrix(), 5).tolist(),
        width=camera.width,
        height=camera.height,
        fx=float(camera.focal_length_x),
        fy=float(camera.focal_length_y),
        cx=float(camera.principal_point_x),
        cy=float(camera.principal_point_y),
    )


def _structure(reconstruction: pycolmap.Reconstruction, max_points: int) -> SparseStructure:
    points = list(reconstruction.points3D.values())
    if len(points) > max_points:
        keep = np.random.default_rng(0).choice(len(points), max_points, replace=False)
        points = [points[i] for i in sorted(keep)]
    images = sorted((i for i in reconstruction.images.values() if i.has_pose), key=lambda i: i.name)
    return SparseStructure(
        points=[tuple(round(float(v), 3) for v in p.xyz) for p in points],
        colors=[tuple(int(c) for c in p.color) for p in points],
        cameras=[tuple(round(float(v), 3) for v in i.projection_center()) for i in images],
        latest=_view(reconstruction, images[-1], images[-1].cam_from_world()) if images else None,
    )
