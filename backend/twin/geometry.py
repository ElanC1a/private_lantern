"""Cameras, projection and visibility.

Conventions (those of reconstruction/photos.py): a camera has a centre and a rotation whose
columns are the camera's right, down and forward directions in model coordinates (COLMAP axes).
Pixels have their origin at the top-left corner of the photo. +y is up in the model.

Visibility: a point counts as seen by a photo only if it projects inside the photo, lies in front
of the camera and is not behind a surface. The surfaces come from a depth buffer per photo:
the phone's own depth (AR scans) or the scan's sparse points splatted into a low-resolution
z-buffer.
"""

from dataclasses import dataclass

import numpy as np


PERSIST_TOLERANCE_M = 0.08


@dataclass(frozen=True)
class Camera:
    centre: np.ndarray
    rotation: np.ndarray
    """Camera → model; columns: right, down, forward."""
    focal: np.ndarray
    principal_point: np.ndarray
    size: tuple[int, int]
    """Width, height in pixels."""

    def to_camera(self, points: np.ndarray) -> np.ndarray:
        return (np.asarray(points, float) - self.centre) @ self.rotation

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Pixels (N, 2) and depth along the optical axis (N,). Depth ≤ 0: behind the camera."""
        local = self.to_camera(points)
        depth = local[:, 2]
        safe = np.where(depth > 1e-9, depth, 1.0)
        pixels = local[:, :2] / safe[:, None] * self.focal + self.principal_point
        return pixels, depth

    def inside(self, pixels: np.ndarray, depth: np.ndarray, margin: float = 0.0) -> np.ndarray:
        width, height = self.size
        return (depth > 1e-9) & (pixels[:, 0] >= margin) & (pixels[:, 0] < width - margin) & (pixels[:, 1] >= margin) & (pixels[:, 1] < height - margin)

    def scaled(self, factor: float) -> "Camera":
        """The same camera for a photo resized by `factor`."""
        width, height = self.size
        # COLMAP's convention: pixel i covers [i, i + 1), so the principal point scales as it is.
        return Camera(self.centre, self.rotation, self.focal * factor, self.principal_point * factor,
                      (max(int(round(width * factor)), 1), max(int(round(height * factor)), 1)))

    def transformed(self, scale: float, rotation: np.ndarray, translation: np.ndarray) -> "Camera":
        """The camera in another frame, where p' = scale · rotation · p + translation."""
        return Camera(scale * rotation @ self.centre + translation, rotation @ self.rotation, self.focal, self.principal_point, self.size)


def depth_buffer(camera: Camera, points: np.ndarray, factor: float = 0.25, splat: int = 2) -> tuple[Camera, np.ndarray]:
    """A z-buffer of `points` seen from `camera`, at `factor` of its resolution. Pixels no point
    hits hold +inf. Each point covers a (2·splat+1)² block, so dense points close into surfaces."""
    small = camera.scaled(factor)
    width, height = small.size
    pixels, depth = small.project(points)
    keep = small.inside(pixels, depth)
    columns, rows, depth = pixels[keep, 0].astype(int), pixels[keep, 1].astype(int), depth[keep].astype(np.float32)
    buffer = np.full(height * width, np.inf, np.float32)
    np.minimum.at(buffer, rows * width + columns, depth)
    buffer = buffer.reshape(height, width)
    if splat > 0:
        import cv2

        # Min-filter: grey erosion of a buffer where inf is "empty".
        finite = np.where(np.isfinite(buffer), buffer, np.float32(3.4e38))
        finite = cv2.erode(finite, np.ones((2 * splat + 1, 2 * splat + 1), np.uint8))
        buffer = np.where(finite < 3e38, finite, np.inf).astype(np.float32)
    return small, buffer


def phone_depth_buffer(camera: Camera, depth: np.ndarray, factor: float = 0.25) -> tuple[Camera, np.ndarray]:
    """The phone's own depth (metres, 0 = unknown) as a z-buffer like `depth_buffer`."""
    import cv2

    small = camera.scaled(factor)
    resized = cv2.resize(depth, small.size, interpolation=cv2.INTER_NEAREST).astype(np.float32)
    return small, np.where(resized > 0, resized, np.inf).astype(np.float32)


def visible(camera: Camera, buffer_camera: Camera, buffer: np.ndarray, points: np.ndarray, tolerance: float) -> tuple[np.ndarray, np.ndarray]:
    """Which `points` the photo sees (not occluded), and their pixels in the full-size photo.

    `tolerance` (model units) is how far behind the buffer's surface a point may lie and still
    count as on it; points where the buffer holds no surface count as seen (nothing in front).
    """
    pixels, depth = camera.project(points)
    seen = camera.inside(pixels, depth)
    small_pixels, small_depth = buffer_camera.project(points)
    columns = np.clip(small_pixels[:, 0].astype(int), 0, buffer_camera.size[0] - 1)
    rows = np.clip(small_pixels[:, 1].astype(int), 0, buffer_camera.size[1] - 1)
    surface = buffer[rows, columns]
    seen &= ~(small_depth > surface + tolerance + 0.03 * surface)
    return seen, pixels


def sample_depth_buffers(points, buffers):
    """Yield each point's in-frame flag, camera depth and nearest reconstructed surface depth."""
    for camera, buffer in buffers:
        pixels, depth = camera.project(points)
        inside = camera.inside(pixels, depth)
        surface = np.full(len(points), np.inf)
        columns, rows = pixels[inside].astype(int).T
        surface[inside] = buffer[rows, columns]
        yield inside, depth, surface


def visibility_evidence(n, samples, tolerance: float, *, diagnostics: bool = False) -> dict:
    """Compare points to the first surface along their rays in each view, in common scan units."""
    in_view = np.zeros(n, int)
    free = np.zeros(n, int)
    occupied = np.zeros(n, int)
    occluded = np.zeros(n, int)
    views = 0
    for inside, depth, surface in samples:
        if not n or inside.mean() < 0.05:
            continue
        views += 1
        known = inside & np.isfinite(surface)
        in_view += inside
        free += known & (surface > depth + tolerance + 0.03 * depth)
        occupied += known & (np.abs(surface - depth) <= tolerance + 0.03 * depth)
        occluded += known & (surface < depth - tolerance - 0.03 * depth)
    looked = in_view > 0

    def share(mask):
        return round(float(mask.mean()), 3) if n else 0.0

    result = {
        "in_view": share(looked), "views": views,
        "free": share(looked & (free >= 2) & (free > occupied)),
        "occupied": share(looked & (occupied > free) & (occupied >= occluded)),
        "occluded": share(looked & (occluded > 0) & (free + occupied == 0)),
    }
    if diagnostics:
        result["no_depth"] = share(looked & ((free + occupied + occluded) == 0))
        result["reached"] = share((free + occupied) > 0)
    return result


def room_frame(points: np.ndarray) -> tuple[float, float]:
    """Floor height and a room radius (90th percentile of floor-plan distances from the median)."""
    floor = float(np.percentile(points[:, 1], 2))
    plan = points[:, [0, 2]]
    radius = float(np.quantile(np.linalg.norm(plan - np.median(plan, axis=0), axis=1), 0.9))
    return floor, max(radius, 1e-9)


def yaw_rotation(yaw: float) -> np.ndarray:
    """Rotation by `yaw` radians about +y (x turns towards -z), as changes.alignment."""
    c, s = np.cos(yaw), np.sin(yaw)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])
