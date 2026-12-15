"""Synthetic scans with known objects, written like a processed scan directory.

A room (floor, walls) with box-shaped furniture, sampled as points with normals; cameras on a
circle around the middle at phone height, looking out and a little down; photos that carry their
view index (so `OraclePerception` knows which view a photo is); optional global transform (the
second scan's own frame and scale) and noise.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from reconstruction import _write_ply
from twin.geometry import Camera, depth_buffer, visible, yaw_rotation
from twin.perception import Detection

PHONE_HEIGHT = 1.45
SIZE = (160, 120)
FOCAL = 120.0


@dataclass
class Thing:
    name: str
    label: str
    centre: tuple[float, float]
    """Floor position x, z (metres)."""
    size: tuple[float, float, float]
    """Width, height, depth."""
    yaw: float = 0.0
    lift: float = 0.0
    """Bottom above the floor."""


@dataclass
class Room:
    width: float = 6.0
    depth: float = 5.0
    height: float = 2.6
    things: list[Thing] = field(default_factory=list)


def sample_box(thing: Thing, spacing: float, rng) -> tuple[np.ndarray, np.ndarray]:
    w, h, d = thing.size
    faces = [((0, 1, 0), (w, d), lambda u, v: (u - w / 2, h, v - d / 2))]
    for sign in (-1, 1):
        faces.append(((sign, 0, 0), (d, h), lambda u, v, s=sign: (s * w / 2, v, u - d / 2)))
        faces.append(((0, 0, sign), (w, h), lambda u, v, s=sign: (u - w / 2, v, s * d / 2)))
    points, normals = [], []
    rotation = yaw_rotation(thing.yaw)
    for normal, (a, b), place in faces:
        n = max(int(a * b / spacing ** 2), 4)
        u, v = rng.uniform(0, a, n), rng.uniform(0, b, n)
        local = np.column_stack([np.broadcast_to(c, u.shape) for c in place(u, v)])
        points.append(local @ rotation.T + [thing.centre[0], thing.lift, thing.centre[1]])
        normals.append(np.tile(rotation @ np.array(normal, float), (n, 1)))
    return np.vstack(points), np.vstack(normals)


def sample_room(room: Room, rng, spacing: float = 0.04) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Points, normals and the index of the thing each point belongs to (-1: structure)."""
    W, D, H = room.width / 2, room.depth / 2, room.height
    parts = [
        (np.column_stack((rng.uniform(-W, W, 9000), np.zeros(9000), rng.uniform(-D, D, 9000))), (0, 1, 0)),
    ]
    for x in (-W, W):
        n = 5000
        parts.append((np.column_stack((np.full(n, x), rng.uniform(0, H, n), rng.uniform(-D, D, n))), (-np.sign(x), 0, 0)))
    for z in (-D, D):
        n = 6000
        parts.append((np.column_stack((rng.uniform(-W, W, n), rng.uniform(0, H, n), np.full(n, z))), (0, 0, -np.sign(z))))
    points = [p for p, _ in parts]
    normals = [np.tile(np.array(n, float), (len(p), 1)) for p, n in parts]
    owner = [np.full(len(p), -1) for p in points]
    for k, thing in enumerate(room.things):
        p, n = sample_box(thing, spacing / 2, rng)
        points.append(p), normals.append(n), owner.append(np.full(len(p), k))
    return np.vstack(points), np.vstack(normals), np.concatenate(owner)


def cameras(n: int = 36, radius: float = 0.8, pitch: float = -0.35) -> list[Camera]:
    result = []
    for k in range(n):
        heading = 2 * np.pi * k / n
        forward = np.array([np.cos(heading) * np.cos(pitch), np.sin(pitch), np.sin(heading) * np.cos(pitch)])
        right = np.cross(forward, [0, 1, 0])
        right /= np.linalg.norm(right)
        down = np.cross(forward, right)
        centre = np.array([radius * np.cos(heading), PHONE_HEIGHT, radius * np.sin(heading)])
        result.append(Camera(centre, np.column_stack((right, down, forward)), np.array([FOCAL, FOCAL]),
                             np.array([SIZE[0] / 2, SIZE[1] / 2]), SIZE))
    return result


@dataclass
class Transform:
    """The scan's own frame: p_scan = scale · R(yaw) · p_world + shift."""

    yaw: float = 0.0
    scale: float = 1.0
    shift: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def points(self, p):
        return self.scale * np.asarray(p) @ yaw_rotation(self.yaw).T + self.shift

    def vectors(self, v):
        return np.asarray(v) @ yaw_rotation(self.yaw).T


def write_scan(root: Path, room: Room, seed: int = 0, transform: Transform = Transform(), noise: float = 0.005, metric: bool = False) -> dict:
    """A processed scan directory. Returns what the oracle needs: per view, the things' masks."""
    rng = np.random.default_rng(seed)
    root.mkdir(parents=True, exist_ok=True)
    world, normals, owner = sample_room(room, rng)
    world = world + rng.normal(0, noise, world.shape)
    xyz = transform.points(world)
    _write_ply(root / "points.ply", xyz, np.full((len(xyz), 3), 128, np.uint8) + (owner[:, None] % 7 * 15).astype(np.uint8), transform.vectors(normals))
    (root / "photos").mkdir(exist_ok=True)
    entries, masks = [], {}
    for k, camera in enumerate(cameras()):
        cam = Camera(transform.points(camera.centre[None])[0], yaw_rotation(transform.yaw) @ camera.rotation, camera.focal, camera.principal_point, camera.size)
        name = f"frame_{k:05d}.jpg"
        photo = np.zeros((SIZE[1], SIZE[0], 3), np.uint8)
        photo[..., 0] = k  # the oracle reads the scan and the view from the photo
        photo[..., 1] = seed % 256
        cv2.imwrite(str(root / "photos" / name), photo, [cv2.IMWRITE_JPEG_QUALITY, 100])
        entries.append({"name": name, "position": cam.centre.tolist(), "rotation": cam.rotation.tolist(),
                        "width": SIZE[0], "height": SIZE[1], "focal": cam.focal.tolist(), "principal_point": cam.principal_point.tolist()})
        small, buffer = depth_buffer(cam, xyz)
        seen, pixels = visible(cam, small, buffer, xyz, 0.05 * transform.scale)
        view_masks = []
        for t, thing in enumerate(room.things):
            hit = seen & (owner == t)
            if hit.sum() < 15:
                continue
            mask = np.zeros((SIZE[1], SIZE[0]), np.uint8)
            px = pixels[hit].astype(int)
            mask[np.clip(px[:, 1], 0, SIZE[1] - 1), np.clip(px[:, 0], 0, SIZE[0] - 1)] = 1
            mask = cv2.dilate(mask, np.ones((5, 5), np.uint8)).astype(bool)
            view_masks.append((thing.label, mask))
        masks[(seed % 256, k)] = view_masks
    (root / "cameras.json").write_text(json.dumps({"cameras": entries}))
    if metric:
        (root / "model_info.json").write_text("{}")
    return masks


class OraclePerception:
    """Perfect masks and labels of the things a view sees (unoccluded parts only)."""

    name = "oracle"
    version = "1"

    def __init__(self, *masks: dict, score: float = 0.9):
        self.masks = {key: value for m in masks for key, value in m.items()}
        self.score = score

    def detect(self, image: np.ndarray) -> list[Detection]:
        key = (int(round(float(np.median(image[..., 1])))), int(round(float(np.median(image[..., 0])))))
        found = []
        for label, mask in self.masks.get(key, []):
            ys, xs = np.nonzero(mask)
            found.append(Detection(label, self.score, mask, (xs.min(), ys.min(), xs.max(), ys.max())))
        return found
