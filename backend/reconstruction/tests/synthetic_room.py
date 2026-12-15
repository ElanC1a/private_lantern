"""Render a video of a synthetic textured room with known geometry and camera path.

Used to test reconstruction without committing recordings. The room is a box with two boxes
("furniture") on the floor. Walls are covered with multi-scale noise so SIFT finds features. The
world is in metres with +y up. The camera walks a circle at eye height and looks around.
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

ROOM = (np.array([-2.5, 0.0, -2.0]), np.array([2.5, 2.6, 2.0]))
FURNITURE = [
    (np.array([0.8, 0.0, -1.6]), np.array([1.6, 0.75, -0.8])),  # table
    (np.array([-1.8, 0.0, 0.8]), np.array([-1.2, 0.9, 1.4])),  # cabinet
]
PIXELS_PER_METRE = 250


@dataclass
class SyntheticVideo:
    path: Path
    camera_centers: np.ndarray  # (num_frames, 3), metres, +y up
    furniture: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)


def _texture(seed: int, height: int, width: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = np.zeros((height, width, 3), np.float32)
    for sigma, weight in [(1.5, 0.6), (4, 1.0), (10, 1.0), (25, 0.8)]:
        noise = rng.standard_normal((height, width, 3)).astype(np.float32)
        noise = cv2.GaussianBlur(noise, (0, 0), sigma)
        image += weight * noise / (noise.std() + 1e-6)
    image = (image - image.min()) / (image.max() - image.min())
    base = rng.uniform(0.2, 0.8, 3).astype(np.float32)  # each face gets its own tint
    return (255 * np.clip(0.5 * base + 0.7 * image - 0.2, 0, 1)).astype(np.uint8)


class _Scene:
    def __init__(self, furniture: list[tuple[np.ndarray, np.ndarray]], seed: int):
        self.boxes = [ROOM, *furniture]
        # One texture per (box, axis, side), sized to the face.
        self.textures = {}
        for b, (lo, hi) in enumerate(self.boxes):
            size = hi - lo
            for axis in range(3):
                u, v = [a for a in range(3) if a != axis]
                h = int(size[v] * PIXELS_PER_METRE) + 2
                w = int(size[u] * PIXELS_PER_METRE) + 2
                for side in range(2):
                    self.textures[b, axis, side] = _texture(seed * 1000 + b * 10 + axis * 2 + side, h, w)

    def render(self, origin: np.ndarray, dirs: np.ndarray) -> np.ndarray:
        """Colour seen along each ray. dirs: (N, 3)."""
        n = len(dirs)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / dirs
        best_t = np.full(n, np.inf)
        best_box = np.full(n, -1)
        best_axis = np.zeros(n, int)
        best_side = np.zeros(n, int)
        for b, (lo, hi) in enumerate(self.boxes):
            t1 = (lo - origin) * inv
            t2 = (hi - origin) * inv
            tnear, tfar = np.minimum(t1, t2), np.maximum(t1, t2)
            if b == 0:  # inside the room: hit where the ray leaves it
                t = tfar.min(axis=1)
                axis = tfar.argmin(axis=1)
                hit = np.ones(n, bool)
            else:  # outside the furniture: hit where the ray enters it
                t = tnear.max(axis=1)
                axis = tnear.argmax(axis=1)
                hit = (t <= tfar.min(axis=1)) & (t > 1e-6)
            closer = hit & (t < best_t)
            best_t[closer], best_box[closer], best_axis[closer] = t[closer], b, axis[closer]
            # Which of the two faces on that axis: 1 = the `hi` face, 0 = the `lo` face.
            d_axis = dirs[np.arange(n), axis]
            side = (d_axis > 0) if b == 0 else (d_axis < 0)
            best_side[closer] = side[closer]
        points = origin + dirs * best_t[:, None]

        colour = np.zeros((n, 3), np.uint8)
        for (b, axis, side), texture in self.textures.items():
            sel = (best_box == b) & (best_axis == axis) & (best_side == side)
            if not sel.any():
                continue
            lo = self.boxes[b][0]
            u, v = [a for a in range(3) if a != axis]
            px = ((points[sel, u] - lo[u]) * PIXELS_PER_METRE).astype(int).clip(0, texture.shape[1] - 1)
            py = ((points[sel, v] - lo[v]) * PIXELS_PER_METRE).astype(int).clip(0, texture.shape[0] - 1)
            colour[sel] = texture[py, px]
        return colour


def camera_path(num_frames: int) -> tuple[np.ndarray, np.ndarray]:
    """Camera centres (N, 3) and world-from-camera rotations (N, 3, 3), OpenCV camera axes."""
    angles = np.linspace(0, 2 * np.pi, num_frames, endpoint=False)
    centers = np.stack([0.8 * np.cos(angles), 1.4 + 0.05 * np.sin(3 * angles), 0.8 * np.sin(angles)], axis=1)
    rotations = []
    for a in angles:
        yaw, pitch = -a + 0.6, -0.2
        forward = np.array([np.cos(pitch) * np.sin(yaw), np.sin(pitch), np.cos(pitch) * np.cos(yaw)])
        right = np.cross(forward, [0.0, 1.0, 0.0])
        right /= np.linalg.norm(right)
        down = np.cross(forward, right)
        rotations.append(np.stack([right, down, forward], axis=1))
    return centers, np.array(rotations)


def render_video(
    path: Path,
    num_frames: int = 120,
    size: tuple[int, int] = (640, 480),
    focal: float = 500.0,
    fps: float = 10.0,
    furniture: list[tuple[np.ndarray, np.ndarray]] = FURNITURE,
    seed: int = 0,
) -> SyntheticVideo:
    width, height = size
    scene = _Scene(furniture, seed)
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    rays_cam = np.stack([(u - width / 2) / focal, (v - height / 2) / focal, np.ones_like(u)], axis=-1).reshape(-1, 3)

    centers, rotations = camera_path(num_frames)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    for center, rotation in zip(centers, rotations):
        rgb = scene.render(center, rays_cam @ rotation.T).reshape(height, width, 3)
        writer.write(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    writer.release()
    return SyntheticVideo(path=path, camera_centers=centers, furniture=list(furniture))
