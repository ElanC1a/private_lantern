"""Turn a COLMAP reconstruction into a clean, upright point cloud.

`extract_points` is the quick version, for previews: filtered points and COLMAP's colours.
`extract_cloud` is the one for the finished model: the same points, plus a surface direction
(normal) per point and colours taken from the frames.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pycolmap
from scipy.spatial import cKDTree

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PointCloudOptions:
    min_track_length: int = 3
    """A point must be seen in at least this many frames. Short tracks are often wrong."""

    max_reprojection_error: float = 2.0
    """In pixels. Points with a larger error are dropped."""

    outlier_percentile: float = 1.0
    """Drop points outside the [p, 100-p] percentile box (stretched by `outlier_margin`) on any axis."""

    outlier_margin: float = 0.25

    outlier_neighbours: int = 8
    outlier_std_ratio: float = 3.0
    """Statistical outlier removal: a point is dropped when its mean distance to its
    `outlier_neighbours` nearest points is more than `outlier_std_ratio` standard deviations
    above the average. Removes the stray points floating in the air. 0 turns it off."""

    normal_neighbours: int = 16
    """Points used to fit the surface direction (normal) of each point, in `extract_cloud`."""

    max_points: int = 100_000
    """Cap on returned points so the JSON stays small. Thinned with a voxel grid."""


@dataclass(frozen=True)
class Cloud:
    """The finished model's points: what `room_model.json`, `points.ply` and the final preview hold."""

    xyz: np.ndarray
    """N x 3 float64"""
    rgb: np.ndarray
    """N x 3 uint8: the median colour of the point in the frames that see it"""
    normals: np.ndarray
    """N x 3 float32, unit length, pointing towards the cameras that see the point. Sparse points
    give rough normals: good for shading, not for measuring."""
    errors: np.ndarray | None = None
    """N float32: standard error of each point's position in metres (AR scans, see
    reconstruction/xr; None elsewhere)."""
    tiers: np.ndarray | None = None
    """N uint8: how each point was measured (models.RoomModel.point_tiers; AR scans, else None)."""


def upright_transform(reconstruction: pycolmap.Reconstruction) -> pycolmap.Sim3d:
    """Similarity that makes +y point up and puts the median point at the origin.

    COLMAP output has an arbitrary orientation. People hold the phone upright while filming, so the
    average "up" direction of the camera images is a good estimate of the real up direction. Making
    every model upright means change detection only has to align before/after scans by a rotation
    around the vertical axis and a shift. +y up matches three.js in the frontend.

    The scale is left unchanged: a single video has no metric scale.
    """
    ups = []
    for image in reconstruction.images.values():
        if image.has_pose:
            world_from_cam = image.cam_from_world().inverse().rotation.matrix()
            ups.append(world_from_cam @ np.array([0.0, -1.0, 0.0]))  # image up is -y in COLMAP cameras
    if not ups:
        return pycolmap.Sim3d()
    up = np.mean(ups, axis=0)
    up /= np.linalg.norm(up)

    rotation = _rotation_between(up, np.array([0.0, 1.0, 0.0]))
    xyz = np.array([p.xyz for p in reconstruction.points3D.values()]).reshape(-1, 3)
    center = np.median(xyz, axis=0) if len(xyz) else np.zeros(3)
    return pycolmap.Sim3d(1.0, pycolmap.Rotation3d(rotation), -rotation @ center)


def _rotation_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Smallest rotation matrix taking unit vector a to unit vector b."""
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c < -1 + 1e-9:  # opposite: turn 180 degrees around any axis perpendicular to a
        axis = np.cross(a, [1.0, 0.0, 0.0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0.0, 0.0, 1.0])
        axis /= np.linalg.norm(axis)
        return 2 * np.outer(axis, axis) - np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1 + c)


def extract_points(reconstruction: pycolmap.Reconstruction, options: PointCloudOptions = PointCloudOptions()) -> tuple[np.ndarray, np.ndarray]:
    """Filtered points (N x 3, float) and their colors (N x 3, uint8 RGB)."""
    _, xyz, rgb = _filter(reconstruction, options)
    return xyz, rgb


def extract_cloud(reconstruction: pycolmap.Reconstruction, frames_dir: Path | None, options: PointCloudOptions = PointCloudOptions()) -> Cloud:
    """The points of `extract_points` (same ones, same order), with normals, and colours from the
    frames in `frames_dir` (COLMAP's own colours where a frame is missing, or without `frames_dir`)."""
    ids, xyz, rgb = _filter(reconstruction, options)
    if len(xyz) == 0:
        return Cloud(xyz, rgb, np.zeros((0, 3), np.float32))
    observations = _observations(reconstruction, ids)
    normals = _normals(xyz, observations, reconstruction, options.normal_neighbours)
    if frames_dir is not None:
        rgb = _median_colours(reconstruction, xyz, rgb, observations, frames_dir)
    return Cloud(xyz, rgb, normals)


def _filter(reconstruction: pycolmap.Reconstruction, options: PointCloudOptions) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """ids, positions and COLMAP colours of the points that pass the filters."""
    kept = [
        (point_id, p) for point_id, p in reconstruction.points3D.items()
        if p.track.length() >= options.min_track_length and p.error <= options.max_reprojection_error
    ]
    ids = np.array([point_id for point_id, _ in kept], dtype=np.int64)
    xyz = np.array([p.xyz for _, p in kept], dtype=np.float64).reshape(-1, 3)
    rgb = np.array([p.color for _, p in kept], dtype=np.uint8).reshape(-1, 3)
    if len(xyz) == 0:
        return ids, xyz, rgb

    lo = np.percentile(xyz, options.outlier_percentile, axis=0)
    hi = np.percentile(xyz, 100 - options.outlier_percentile, axis=0)
    margin = (hi - lo) * options.outlier_margin
    inside = np.all((xyz >= lo - margin) & (xyz <= hi + margin), axis=1)
    ids, xyz, rgb = ids[inside], xyz[inside], rgb[inside]

    if options.outlier_std_ratio > 0 and len(xyz) > options.outlier_neighbours + 1:
        _, distances = _nearest(xyz, options.outlier_neighbours + 1)  # the first neighbour is the point itself
        mean = distances[:, 1:].mean(axis=1)
        keep = mean <= mean.mean() + options.outlier_std_ratio * mean.std()
        ids, xyz, rgb = ids[keep], xyz[keep], rgb[keep]

    if len(xyz) > options.max_points:
        keep = _voxel_thin(xyz, options.max_points)
        ids, xyz, rgb = ids[keep], xyz[keep], rgb[keep]
    return ids, xyz, rgb


def _nearest(xyz: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Indices (N x k) and distances (N x k) of each point's k nearest points, itself first."""
    distances, indices = cKDTree(xyz).query(xyz, k=min(k, len(xyz)))
    return indices.reshape(len(xyz), -1), distances.reshape(len(xyz), -1)


@dataclass(frozen=True)
class _Observations:
    """Every sighting of a kept point in a frame (flat arrays, one entry per sighting)."""

    point: np.ndarray
    """index into the kept points"""
    image: np.ndarray
    """COLMAP image id"""


def _observations(reconstruction: pycolmap.Reconstruction, ids: np.ndarray) -> _Observations:
    points, images = [], []
    for index, point_id in enumerate(ids.tolist()):
        for element in reconstruction.points3D[point_id].track.elements:
            points.append(index)
            images.append(element.image_id)
    return _Observations(np.array(points, dtype=np.int64), np.array(images, dtype=np.int64))


def _normals(xyz: np.ndarray, observations: _Observations, reconstruction: pycolmap.Reconstruction, k: int) -> np.ndarray:
    """Normal of the plane through each point's k nearest points, turned to face its cameras."""
    neighbours, _ = _nearest(xyz, k)
    local = xyz[neighbours] - xyz[neighbours].mean(axis=1, keepdims=True)
    covariance = np.einsum("nki,nkj->nij", local, local)
    _, vectors = np.linalg.eigh(covariance)
    normals = vectors[:, :, 0]  # eigenvector of the smallest eigenvalue: across the surface

    # A point is seen from the side its surface faces: flip each normal towards its cameras.
    centres = {image_id: image.projection_center() for image_id, image in reconstruction.images.items() if image.has_pose}
    seen = np.isin(observations.image, list(centres))
    towards = np.zeros_like(xyz)
    camera = np.array([centres[i] for i in observations.image[seen].tolist()]).reshape(-1, 3)
    np.add.at(towards, observations.point[seen], camera - xyz[observations.point[seen]])
    flip = np.einsum("ni,ni->n", normals, towards) < 0
    normals[flip] *= -1
    return (normals / np.linalg.norm(normals, axis=1, keepdims=True)).astype(np.float32)


def _median_colours(reconstruction: pycolmap.Reconstruction, xyz: np.ndarray, rgb: np.ndarray,
                    observations: _Observations, frames_dir: Path) -> np.ndarray:
    """Median colour of each point over the frames that see it. COLMAP averages them, so one
    frame with a reflection or a person walking by tints the point; the median ignores it."""
    samples = np.full((len(observations.point), 3), -1, dtype=np.int16)
    for image_id in np.unique(observations.image).tolist():
        if image_id not in reconstruction.images or not reconstruction.images[image_id].has_pose:
            continue
        image = reconstruction.images[image_id]
        frame = cv2.imread(str(frames_dir / image.name))
        if frame is None:
            continue
        rows = np.flatnonzero(observations.image == image_id)
        camera = reconstruction.cameras[image.camera_id]
        in_camera = (image.cam_from_world().matrix() @ np.c_[xyz[observations.point[rows]], np.ones(len(rows))].T).T
        pixels = np.asarray(camera.img_from_cam(in_camera), dtype=np.float64).reshape(-1, 2)
        pixels *= [frame.shape[1] / camera.width, frame.shape[0] / camera.height]  # in case the frame is stored at another size
        x = np.floor(pixels[:, 0]).astype(np.int64)  # COLMAP puts pixel centres at +0.5
        y = np.floor(pixels[:, 1]).astype(np.int64)
        valid = (in_camera[:, 2] > 0) & (x >= 0) & (y >= 0) & (x < frame.shape[1]) & (y < frame.shape[0])
        samples[rows[valid]] = frame[y[valid], x[valid], ::-1]  # BGR → RGB

    out = rgb.copy()
    have = samples[:, 0] >= 0
    point = observations.point[have]
    if len(point) == 0:
        log.warning("no frames found for colouring the points in %s", frames_dir)
        return out
    counts = np.bincount(point, minlength=len(xyz))
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    middle = starts + (counts - 1) // 2
    coloured = counts > 0
    for channel in range(3):
        values = samples[have, channel]
        order = np.lexsort((values, point))  # by point, then by value within each point
        out[coloured, channel] = values[order][middle[coloured]]
    return out


def _voxel_thin(xyz: np.ndarray, max_points: int) -> np.ndarray:
    """Indices of at most `max_points` points, one per voxel, with the smallest voxel size (within
    5%) that fits: growing it in big steps alone can end up with half the points allowed."""
    if len(xyz) <= max_points:
        return np.arange(len(xyz))
    origin = xyz.min(axis=0)
    extent = float(np.max(xyz.max(axis=0) - origin))
    if extent <= 0:
        return np.arange(1)

    def thin(voxel: float) -> np.ndarray:
        cells = np.floor((xyz - origin) / voxel).astype(np.int64)
        size = cells.max(axis=0) + 1
        _, first = np.unique((cells[:, 0] * size[1] + cells[:, 1]) * size[2] + cells[:, 2], return_index=True)
        return np.sort(first)

    large = extent / np.cbrt(max_points)  # a first guess; bracket the answer between small and large
    best = thin(large)
    while len(best) > max_points:
        large *= 2
        best = thin(large)
    small = large / 2
    while small > extent * 1e-6 and len(keep := thin(small)) <= max_points:  # (many identical points)
        large, small, best = small, small / 2, keep
    while large / small > 1.05:
        middle = np.sqrt(small * large)
        keep = thin(middle)
        if len(keep) <= max_points:
            large, best = middle, keep
        else:
            small = middle
    return best
