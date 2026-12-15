"""Photo-like synthetic rooms for the frontend's built-in examples.

The test room (tests/synthetic_room.py) is covered in coloured noise: ideal for feature matching,
but its photos look like noise too. These rooms are made to look like rooms: painted
walls with pictures, shelves, boards and windows, wooden floors, furniture of wood, paint and
fabric, lit by ceiling lamps with soft shadows and ambient occlusion. The lighting is baked into
the textures, so every frame sees the same colours, as in a real room with matte surfaces.

Each room has a before and an after layout (something moved, taken away or put down), filmed on
the same path (demo_geometry.DEMO_WALKS): a lap near the walls looking in across the middle, then
the small lap in the middle looking out at the walls, so the whole room is filmed. (On two different walks, the change detection reads surfaces that only one walk
saw as missing or new: see changes/README.md.)

    python -m reconstruction.demo_rooms render data/demo_rooms            # frames only
    python -m reconstruction.demo_rooms run data/demo_rooms --api http://localhost:8100
    python -m reconstruction.demo_rooms check data/demo_rooms      # alignment against the truth

`run` also sends the frames through a local API: reconstruction and the comparison of each
pair. It writes
`<out>/manifest.json` (scan and comparison ids per room), from which
frontend/scripts/export-demo.mjs copies everything into the frontend.
"""

import argparse
import json
import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from demo_geometry import (
    DEMO_FOCAL as FOCAL,
    DEMO_FRAME_COUNT as NUM_FRAMES,
    DEMO_HEIGHT as HEIGHT,
    DEMO_WIDTH as WIDTH,
    DEMO_WALKS,
    SEMINAR_WALKS,
    circular_camera_poses,
    demo_walk_poses,
    fit_camera_path,
)

PX = 200
"""Albedo texels per metre."""
LIGHT_PX = 16
"""Lighting texels per metre (lighting is smooth)."""
SUPERSAMPLE = 2
RAY_BAND = 1 << 18
"""Rays traced together."""

# A material paints the albedo (sRGB, 0-1) of one face: make(rng, rows, cols, face) with rows
# along the face's row axis (y on vertical faces, z on horizontal ones), from its low end.
Material = Callable[[np.random.Generator, int, int, tuple[int, int]], np.ndarray]


@dataclass
class Box:
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]
    material: Material
    seed: int
    """Keeps a piece of furniture's look when it moves."""


@dataclass
class Decor:
    """Something flat on a face of the room: a picture, a window, a rug, a lamp."""

    face: str
    """"x-", "x+", "z-", "z+" (walls, by the axis they face along), "floor" or "ceiling"."""
    cols: tuple[float, float]
    """World coordinates along the face's column axis (z on x-walls, else x)."""
    rows: tuple[float, float]
    """Height above the floor on walls, z on the floor and ceiling."""
    paint: Callable[[np.random.Generator, int, int], tuple[np.ndarray, np.ndarray | None]]
    """(rgb drawn top row first, emissive mask or None)"""
    seed: int


@dataclass
class Room:
    key: str
    size: tuple[float, float, float]
    """Width (x), height (y), depth (z); the room is centred on x = z = 0, floor at y = 0."""
    floor: Material
    ceiling: Material
    walls: Material
    decor: list[Decor]
    lights: list[tuple[float, float, float, float]]
    """Ceiling lamps: centre x, z and size x, z."""
    before: list[Box]
    after: list[Box]
    seed: int = 0
    path: dict = field(default_factory=dict)
    """A circle in the middle: centre (x, z), radius, height. The shipped rooms are filmed on
    demo_geometry.DEMO_WALKS (this circle and a lap near the walls); benchmarks/synthetic_walks.py
    walks this circle alone."""


# --- textures ---------------------------------------------------------------------------------


def _noise(rng: np.random.Generator, rows: int, cols: int, sigma: float, sigma_y: float | None = None) -> np.ndarray:
    n = rng.standard_normal((rows, cols)).astype(np.float32)
    if sigma > 0:
        n = cv2.GaussianBlur(n, (0, 0), sigmaX=sigma, sigmaY=sigma if sigma_y is None else sigma_y)
    return n / (n.std() + 1e-6)


def paint(colour, amount: float = 0.03) -> Material:
    def make(rng, rows, cols, face):
        shade = 1 + amount * _noise(rng, rows, cols, 2.0) + 0.7 * amount * _noise(rng, rows, cols, 30)
        return np.asarray(colour, np.float32) * shade[..., None]

    return make


def planks(colour, width: float = 0.16, length: float = 1.3, contrast: float = 0.13) -> Material:
    """Wooden floorboards, long along x."""

    def make(rng, rows, cols, face):
        wpx, lpx = max(4, int(width * PX)), max(8, int(length * PX))
        r = np.arange(rows)[:, None]
        c = np.arange(cols)[None, :]
        board_row = r // wpx
        offset = (board_row * 37 % 11) * lpx // 11
        board = board_row * 4096 + (c + offset) // lpx
        tones = rng.uniform(0.78, 1.15, int(board.max()) + 1).astype(np.float32)
        hue = rng.uniform(-0.04, 0.04, int(board.max()) + 1).astype(np.float32)
        grain = _noise(rng, rows, cols, 28, 1.0)
        fine = _noise(rng, rows, cols, 0.7)
        knots = np.clip(_noise(rng, rows, cols, 6) - 2.6, 0, None)
        img = np.asarray(colour, np.float32) * (tones[board] * (1 + contrast * grain + 0.035 * fine - 0.25 * knots))[..., None]
        img[..., 0] *= 1 + hue[board]
        gap = (r % wpx < 2) | ((c + offset) % lpx < 2)
        img[np.broadcast_to(gap, (rows, cols))] *= 0.45
        return img

    return make


def wood(colour, contrast: float = 0.16) -> Material:
    def make(rng, rows, cols, face):
        grain = _noise(rng, rows, cols, 22, 1.2)  # along the columns: x, or z on x-facing sides
        return np.asarray(colour, np.float32) * (1 + contrast * grain + 0.03 * _noise(rng, rows, cols, 0.7))[..., None]

    return make


def fabric(colour) -> Material:
    def make(rng, rows, cols, face):
        weave = 0.07 * _noise(rng, rows, cols, 0.6) + 0.05 * _noise(rng, rows, cols, 7)
        r = np.arange(rows)[:, None]
        seam = (r % int(0.45 * PX) < 2) * 0.12 if face[0] != 1 else 0
        return np.asarray(colour, np.float32) * (1 + weave - seam)[..., None]

    return make


def ceiling_tiles(colour=(0.9, 0.9, 0.88), tile: float = 0.6) -> Material:
    def make(rng, rows, cols, face):
        t = int(tile * PX)
        r = np.arange(rows)[:, None]
        c = np.arange(cols)[None, :]
        tone = rng.uniform(0.95, 1.03, (rows // t + 1, cols // t + 1)).astype(np.float32)
        speckle = np.clip(_noise(rng, rows, cols, 0.8) - 2.0, 0, None)
        img = np.asarray(colour, np.float32) * (tone[r // t, c // t] * (1 - 0.18 * speckle) * (1 + 0.02 * _noise(rng, rows, cols, 20)))[..., None]
        img[np.broadcast_to((r % t < 3) | (c % t < 3), (rows, cols))] *= 0.78
        return img

    return make


def canvas(colour=(0.93, 0.92, 0.88), seam: float = 1.0) -> Material:
    """Tent fabric: off-white with seams and gentle sagging folds."""

    def make(rng, rows, cols, face):
        c = np.arange(cols)[None, :]
        folds = 0.05 * np.sin(2 * np.pi * c / (seam * PX)) + 0.03 * _noise(rng, rows, cols, 40)
        img = np.asarray(colour, np.float32) * (1 + folds + 0.025 * _noise(rng, rows, cols, 0.8))[..., None]
        img[np.broadcast_to(c % int(seam * PX) < 4, (rows, cols))] *= 0.8
        return img

    return make


def cabinet(colour, front: tuple[int, int], drawers: int = 3) -> Material:
    """Painted cabinet with drawers and handles on its front face."""
    body = paint(colour, 0.02)

    def make(rng, rows, cols, face):
        img = body(rng, rows, cols, face)
        if face != front:
            return img
        for k in range(1, drawers):
            y = rows * k // drawers
            img[max(0, y - 2) : y + 2] *= 0.35
        for k in range(drawers):
            y = int(rows * (k + 0.5) / drawers)
            x0, x1 = int(cols * 0.4), int(cols * 0.6)
            img[y - 3 : y + 3, x0:x1] = (0.75, 0.75, 0.78)
            img[y + 3 : y + 5, x0:x1] *= 0.5
        img[:, :3] *= 0.6
        img[:, -3:] *= 0.6
        return img

    return make


def books(case_colour, front: tuple[int, int], shelf: float = 0.38) -> Material:
    """A bookcase: wooden, with rows of book spines on its front face."""
    body = wood(case_colour)
    palette = np.array([(0.55, 0.12, 0.1), (0.1, 0.25, 0.45), (0.85, 0.75, 0.55), (0.2, 0.4, 0.25), (0.15, 0.15, 0.18), (0.8, 0.45, 0.15), (0.6, 0.55, 0.5), (0.35, 0.2, 0.35), (0.9, 0.9, 0.85)], np.float32)

    def make(rng, rows, cols, face):
        img = body(rng, rows, cols, face)
        if face != front:
            return img
        s = int(shelf * PX)
        board = 6
        for y0 in range(board, rows - s // 2, s):
            y1 = min(rows - board, y0 + s - board)
            img[y0:y1] = np.asarray(case_colour, np.float32) * 0.25  # the dark inside of the shelf
            x = 4
            while x < cols - 4:
                w = min(int(rng.integers(5, 12)), cols - 4 - x)
                h = int((y1 - y0) * rng.uniform(0.62, 0.95))
                colour = palette[rng.integers(len(palette))] * rng.uniform(0.75, 1.15)
                if rng.random() < 0.06:
                    x += int(rng.integers(10, 40))  # a gap
                    continue
                img[y0 : y0 + h, x : x + w - 1] = colour
                if rng.random() < 0.5:
                    band = y0 + int(h * rng.uniform(0.6, 0.85))
                    img[band : band + 3, x : x + w - 1] = (0.85, 0.75, 0.3) if rng.random() < 0.5 else (0.95, 0.95, 0.9)
                img[y0 : y0 + h, x + w - 1] *= 0.5
                x += max(w, 1)
        return np.clip(img, 0, 1)

    return make


def foliage(colour=(0.22, 0.42, 0.18)) -> Material:
    def make(rng, rows, cols, face):
        leaves = np.clip(0.55 + 0.35 * _noise(rng, rows, cols, 2.5) + 0.2 * _noise(rng, rows, cols, 9), 0.1, 1.3)
        img = np.asarray(colour, np.float32) * leaves[..., None]
        img[..., 1] *= 1 + 0.15 * _noise(rng, rows, cols, 4)
        return img

    return make


def crate(colour=(0.62, 0.48, 0.3)) -> Material:
    slats = planks(colour, width=0.12, length=10.0, contrast=0.2)

    def make(rng, rows, cols, face):
        img = slats(rng, rows, cols, face)
        img[:8] *= 0.7
        img[-8:] *= 0.7
        img[:, :8] *= 0.7
        img[:, -8:] *= 0.7
        return img

    return make


# --- things on the walls (drawn with the top row first) ---------------------------------------


def _frame(img: np.ndarray, width: int, colour) -> None:
    img[:width] = colour
    img[-width:] = colour
    img[:, :width] = colour
    img[:, -width:] = colour


def picture(rng, rows, cols):
    """A framed abstract painting."""
    palette = rng.uniform(0.1, 0.95, (5, 3)).astype(np.float32)
    fields = np.stack([_noise(rng, rows, cols, rng.uniform(6, 30)) for _ in palette])
    weights = np.exp(2.2 * (fields - fields.max(0)))  # a softmax: which colour wins where
    weights /= weights.sum(0)
    img = np.tensordot(weights, palette, axes=(0, 0)).astype(np.float32)
    img *= (1 + 0.06 * _noise(rng, rows, cols, 1.0))[..., None]
    for _ in range(int(rng.integers(3, 8))):  # a few brush strokes
        pts = (rng.uniform(0, 1, (4, 2)) * (cols, rows)).astype(np.int32)
        cv2.polylines(img, [pts], False, tuple(float(v) for v in rng.uniform(0, 1, 3)), int(rng.integers(2, 6)), cv2.LINE_AA)
    _frame(img, max(3, rows // 30), (0.92, 0.92, 0.9))
    _frame(img, max(3, rows // 45), (0.12, 0.09, 0.07))
    return img, None


def poster(rng, rows, cols):
    """A poster: coloured header, title, an image and lines of text."""
    img = np.full((rows, cols, 3), rng.uniform(0.85, 0.97, 3), np.float32)
    accent = rng.uniform(0.1, 0.8, 3).astype(np.float32)
    img[: rows // 5] = accent
    y = rows // 5 + rows // 20
    for _ in range(2):
        w = int(cols * rng.uniform(0.4, 0.8))
        img[y : y + rows // 22, cols // 10 : cols // 10 + w] = 0.12
        y += rows // 14
    photo, _ = picture(rng, rows // 3, int(cols * 0.8))
    img[y : y + photo.shape[0], cols // 10 : cols // 10 + photo.shape[1]] = photo
    y += photo.shape[0] + rows // 25
    while y < rows - rows // 12:
        w = int(cols * rng.uniform(0.5, 0.8))
        img[y : y + max(2, rows // 80), cols // 10 : cols // 10 + w] = 0.3
        y += rows // 35
    return img, None


def whiteboard(rng, rows, cols):
    img = np.full((rows, cols, 3), 0.94, np.float32)
    img *= (1 - 0.03 * np.clip(_noise(rng, rows, cols, 25), 0, None))[..., None]  # smudges
    inks = [(0.1, 0.2, 0.6), (0.1, 0.1, 0.12), (0.7, 0.12, 0.1), (0.1, 0.45, 0.2)]
    for _ in range(int(rng.integers(6, 12))):  # handwriting: rows of small wiggles
        ink = inks[rng.integers(len(inks))]
        x0 = int(rng.uniform(0.05, 0.6) * cols)
        y0 = int(rng.uniform(0.1, 0.9) * rows)
        n = int(rng.integers(20, 70))
        xs = x0 + np.cumsum(rng.uniform(2, 6, n))
        ys = y0 + 4 * np.sin(np.cumsum(rng.uniform(0.6, 1.6, n))) + rng.normal(0, 1, n)
        pts = np.stack([xs, ys], 1).astype(np.int32)
        cv2.polylines(img, [pts], False, ink, 2, cv2.LINE_AA)
    for _ in range(2):  # a diagram
        ink = inks[rng.integers(len(inks))]
        c = (int(rng.uniform(0.2, 0.8) * cols), int(rng.uniform(0.3, 0.7) * rows))
        cv2.rectangle(img, (c[0] - 40, c[1] - 25), (c[0] + 40, c[1] + 25), ink, 2, cv2.LINE_AA)
        cv2.arrowedLine(img, (c[0] + 40, c[1]), (c[0] + 110, c[1] + 30), ink, 2, cv2.LINE_AA)
    _frame(img, max(4, rows // 40), (0.72, 0.73, 0.75))
    img[-max(8, rows // 18) :] = (0.65, 0.66, 0.68)  # the pen tray
    return img, None


def blackboard(rng, rows, cols):
    img = np.empty((rows, cols, 3), np.float32)
    img[:] = (0.13, 0.22, 0.18)
    img *= (1 + 0.15 * np.clip(_noise(rng, rows, cols, 18), -1, 2))[..., None]
    for _ in range(int(rng.integers(8, 14))):
        x0 = int(rng.uniform(0.03, 0.6) * cols)
        y0 = int(rng.uniform(0.08, 0.92) * rows)
        n = int(rng.integers(25, 80))
        xs = x0 + np.cumsum(rng.uniform(2, 6, n))
        ys = y0 + 5 * np.sin(np.cumsum(rng.uniform(0.5, 1.5, n)))
        cv2.polylines(img, [np.stack([xs, ys], 1).astype(np.int32)], False, (0.85, 0.85, 0.8), 2, cv2.LINE_AA)
    cv2.circle(img, (int(cols * 0.8), int(rows * 0.4)), rows // 6, (0.85, 0.85, 0.8), 2, cv2.LINE_AA)
    _frame(img, max(5, rows // 30), (0.45, 0.32, 0.2))
    return img, None


def window(rng, rows, cols):
    """A window onto a bright day: sky, trees and buildings. The glass glows."""
    v = np.linspace(0, 1, rows, dtype=np.float32)[:, None, None]
    sky = (1 - v) * np.array([0.55, 0.72, 0.95], np.float32) + v * np.array([0.85, 0.9, 0.95], np.float32)
    img = np.broadcast_to(sky, (rows, cols, 3)).copy()
    img *= (1 + 0.04 * _noise(rng, rows, cols, 20))[..., None]  # clouds
    horizon = int(rows * 0.62)
    x = 0
    while x < cols:  # buildings
        w = int(rng.integers(cols // 10, cols // 4))
        h = int(rng.integers(rows // 10, rows // 3))
        img[horizon - h : horizon, x : x + w] = rng.uniform(0.55, 0.85, 3) * (0.9, 0.88, 0.85)
        for wy in range(horizon - h + 8, horizon - 6, 14):
            img[wy : wy + 6, x + 6 : x + w - 6 : 3] *= 0.7
        x += w + int(rng.integers(0, cols // 12))
    trees = np.clip(_noise(rng, rows, cols, 5) + 1.2 - 3 * np.abs(np.linspace(-1, 1, rows)[:, None] - 0.35), 0, 1)
    img = img * (1 - trees[..., None]) + trees[..., None] * np.array([0.25, 0.42, 0.2], np.float32)
    img[horizon + rows // 8 :] = (0.4, 0.55, 0.3)  # a lawn
    emit = np.ones((rows, cols), bool)
    bar = max(5, rows // 25)
    _frame(emit, bar, False)  # the frame and the cross bars are white paint, not glass
    emit[:, cols // 2 - bar // 2 : cols // 2 + bar // 2] = False
    emit[rows // 2 - bar // 2 : rows // 2 + bar // 2] = False
    img[~emit] = (0.93, 0.93, 0.92)
    return img, emit


def door(rng, rows, cols):
    img = wood((0.55, 0.38, 0.24))(rng, rows, cols, (0, 0))
    for y0, y1 in ((0.08, 0.45), (0.55, 0.92)):
        cv2.rectangle(img, (int(cols * 0.15), int(rows * y0)), (int(cols * 0.85), int(rows * y1)), (0.3, 0.2, 0.13), 3, cv2.LINE_AA)
    cv2.rectangle(img, (int(cols * 0.8), int(rows * 0.5)), (int(cols * 0.92), int(rows * 0.53)), (0.8, 0.8, 0.82), -1)
    _frame(img, max(6, cols // 18), (0.92, 0.92, 0.9))
    return img, None


def clock(rng, rows, cols):
    img = np.full((rows, cols, 3), 0.85, np.float32)  # wall-coloured backing, mostly covered
    c, r = (cols // 2, rows // 2), min(rows, cols) // 2 - 2
    cv2.circle(img, c, r, (0.1, 0.1, 0.1), -1, cv2.LINE_AA)
    cv2.circle(img, c, int(r * 0.9), (0.97, 0.97, 0.95), -1, cv2.LINE_AA)
    for k in range(12):
        a = k * np.pi / 6
        p0 = (int(c[0] + 0.7 * r * np.sin(a)), int(c[1] - 0.7 * r * np.cos(a)))
        p1 = (int(c[0] + 0.82 * r * np.sin(a)), int(c[1] - 0.82 * r * np.cos(a)))
        cv2.line(img, p0, p1, (0.1, 0.1, 0.1), 3, cv2.LINE_AA)
    cv2.line(img, c, (int(c[0] + 0.5 * r), int(c[1] - 0.2 * r)), (0.1, 0.1, 0.1), 4, cv2.LINE_AA)
    cv2.line(img, c, (int(c[0] - 0.1 * r), int(c[1] - 0.75 * r)), (0.1, 0.1, 0.1), 3, cv2.LINE_AA)
    return img, None


def noticeboard(rng, rows, cols):
    img = np.empty((rows, cols, 3), np.float32)
    img[:] = (0.62, 0.45, 0.3)
    img *= (1 + 0.15 * _noise(rng, rows, cols, 0.8))[..., None]
    for _ in range(int(rng.integers(6, 11))):
        w, h = int(rng.uniform(0.15, 0.3) * cols), int(rng.uniform(0.2, 0.4) * rows)
        x, y = int(rng.uniform(0, cols - w)), int(rng.uniform(0, rows - h))
        sheet, _ = poster(rng, h, w) if rng.random() < 0.5 else (np.full((h, w, 3), rng.uniform(0.8, 1.0, 3), np.float32), None)
        if sheet.mean() > 0.85:
            for ly in range(h // 6, h - 6, max(5, h // 12)):
                sheet[ly : ly + 2, w // 8 : int(w * rng.uniform(0.5, 0.9))] = 0.3
        img[y : y + h, x : x + w] = sheet
        cv2.circle(img, (x + w // 2, y + 5), 4, tuple(float(v) for v in rng.uniform(0, 1, 3)), -1)
    _frame(img, max(5, rows // 30), (0.4, 0.28, 0.18))
    return img, None


def radiator(rng, rows, cols):
    img = np.full((rows, cols, 3), 0.9, np.float32)
    img[:, :: max(6, cols // 40)] *= 0.7
    img[:5] *= 0.8
    return img, None


def banner(text_colour, background):
    def make(rng, rows, cols):
        img = np.full((rows, cols, 3), background, np.float32)
        x = cols // 12
        while x < cols - cols // 12:  # big "letters"
            w = int(rng.integers(rows // 4, rows // 2))
            if rng.random() < 0.85:
                cv2.rectangle(img, (x, rows // 4), (x + w, 3 * rows // 4), text_colour, max(4, rows // 12))
            x += w + rows // 6
        img[: rows // 10] = text_colour
        img[-rows // 10 :] = text_colour
        return img, None

    return make


def rug(rng, rows, cols):
    base = rng.uniform(0.3, 0.6, 3).astype(np.float32)
    img = np.broadcast_to(base, (rows, cols, 3)).copy()
    r = np.minimum(np.arange(rows), np.arange(rows)[::-1])[:, None]
    c = np.minimum(np.arange(cols), np.arange(cols)[::-1])[None, :]
    border = np.minimum(r, c)
    img[np.broadcast_to(border < rows // 10, (rows, cols))] *= 0.55
    img[np.broadcast_to((border > rows // 8) & (border < rows // 8 + 10), (rows, cols))] = (0.85, 0.78, 0.6)
    motif = np.clip(_noise(rng, rows, cols, 10), -1, 1) * 0.18
    img *= (1 + motif + 0.08 * _noise(rng, rows, cols, 0.7))[..., None]
    return img, None


def lamp(rng, rows, cols):
    img = np.full((rows, cols, 3), (1.0, 0.97, 0.9), np.float32)
    emit = np.ones((rows, cols), bool)
    b = max(3, min(rows, cols) // 12)
    _frame(img, b, (0.75, 0.75, 0.75))
    emit[:b] = emit[-b:] = False
    emit[:, :b] = emit[:, -b:] = False
    return img, emit


# --- the scene: textures, baked light, rendering ---------------------------------------------


@dataclass
class _Face:
    box: int
    axis: int
    side: int
    row_axis: int
    col_axis: int
    origin: np.ndarray  # lo corner of the face (row, col)
    texture: np.ndarray  # rows x cols x 3, uint8 sRGB, light baked in


def _axes(axis: int) -> tuple[int, int]:
    return (2, 0) if axis == 1 else (1, 2 if axis == 0 else 0)


FACE_NAMES = {"x-": (0, 0), "x+": (0, 1), "floor": (1, 0), "ceiling": (1, 1), "z-": (2, 0), "z+": (2, 1)}


class Scene:
    def __init__(self, room: Room, layout: str, exposure: float | None = None):
        width, height, depth = room.size
        self.room = room
        self.boxes = [(np.array([-width / 2, 0, -depth / 2]), np.array([width / 2, height, depth / 2]))]
        materials: list[Material] = [None]
        seeds = [room.seed]
        for b in getattr(room, layout):
            self.boxes.append((np.array(b.lo, float), np.array(b.hi, float)))
            materials.append(b.material)
            seeds.append(b.seed)

        albedo, emit = {}, {}
        for i, (lo, hi) in enumerate(self.boxes):
            for axis in range(3):
                for side in range(2):
                    if i > 0 and axis == 1 and side == 0:
                        continue  # the bottom of a piece of furniture: never seen
                    r_ax, c_ax = _axes(axis)
                    rows = max(2, int(round((hi[r_ax] - lo[r_ax]) * PX)))
                    cols = max(2, int(round((hi[c_ax] - lo[c_ax]) * PX)))
                    rng = np.random.default_rng((seeds[i], axis, side))
                    if i == 0:
                        material = room.floor if (axis, side) == (1, 0) else room.ceiling if (axis, side) == (1, 1) else room.walls
                    else:
                        material = materials[i]
                    albedo[i, axis, side] = np.clip(material(rng, rows, cols, (axis, side)), 0, 1).astype(np.float32)
                    emit[i, axis, side] = np.zeros((rows, cols), bool)

        lo0 = self.boxes[0][0]
        for d in room.decor:
            axis, side = FACE_NAMES[d.face]
            r_ax, c_ax = _axes(axis)
            row_lo = 0.0 if axis != 1 else lo0[2]  # wall rows are heights above the floor
            r0, r1 = int((d.rows[0] - row_lo) * PX), int((d.rows[1] - row_lo) * PX)
            c0, c1 = int((d.cols[0] - lo0[c_ax]) * PX), int((d.cols[1] - lo0[c_ax]) * PX)
            rgb, mask = d.paint(np.random.default_rng(d.seed), r1 - r0, c1 - c0)
            tex = albedo[0, axis, side]
            tex[r0:r1, c0:c1] = np.flipud(np.clip(rgb, 0, 1))  # drawn top first, stored bottom first
            if mask is not None:
                emit[0, axis, side][r0:r1, c0:c1] = np.flipud(mask)
        for x, z, sx, sz in room.lights:
            tex = albedo[0, 1, 1]
            r0, c0 = int((z - sz / 2 - lo0[2]) * PX), int((x - sx / 2 - lo0[0]) * PX)
            rgb, mask = lamp(None, int(sz * PX), int(sx * PX))
            tex[r0 : r0 + rgb.shape[0], c0 : c0 + rgb.shape[1]] = rgb
            emit[0, 1, 1][r0 : r0 + rgb.shape[0], c0 : c0 + rgb.shape[1]] = mask

        light, floor_direct = self._bake_light(albedo.keys())
        self.exposure = exposure if exposure is not None else 1.0 / max(np.median(floor_direct), 1e-6)
        self.faces: dict[int, _Face] = {}
        for key, tex in albedo.items():
            i, axis, side = key
            r_ax, c_ax = _axes(axis)
            lit = cv2.resize(light[key], (tex.shape[1], tex.shape[0]), interpolation=cv2.INTER_LINEAR)
            linear = tex**2.2 * (lit * self.exposure)[..., None]
            out = 1 - np.exp(-1.7 * linear)  # soft highlights, like a camera
            glow = 1 - np.exp(-2.4 * tex**2.2 * 1.6)
            out[emit[key]] = glow[emit[key]]
            srgb = np.clip(out, 0, 1) ** (1 / 2.2)
            lo, hi = self.boxes[i]
            self.faces[(i * 3 + axis) * 2 + side] = _Face(i, axis, side, r_ax, c_ax, np.array([lo[r_ax], lo[c_ax]]), (srgb * 255 + 0.5).astype(np.uint8))

    def _face_points(self, key, step: float):
        i, axis, side = key
        lo, hi = self.boxes[i]
        r_ax, c_ax = _axes(axis)
        rows = max(2, int(round((hi[r_ax] - lo[r_ax]) / step)))
        cols = max(2, int(round((hi[c_ax] - lo[c_ax]) / step)))
        rr, cc = np.meshgrid((np.arange(rows) + 0.5) / rows, (np.arange(cols) + 0.5) / cols, indexing="ij")
        p = np.zeros((rows, cols, 3))
        p[..., r_ax] = lo[r_ax] + rr * (hi[r_ax] - lo[r_ax])
        p[..., c_ax] = lo[c_ax] + cc * (hi[c_ax] - lo[c_ax])
        p[..., axis] = hi[axis] if side else lo[axis]
        n = np.zeros(3)
        n[axis] = (1 if side == 0 else -1) if i == 0 else (-1 if side == 0 else 1)  # room faces look in
        return p.reshape(-1, 3), n, (rows, cols)

    def _bake_light(self, keys):
        """Direct light from the ceiling lamps (soft shadows) plus ambient light with occlusion."""
        room = self.room
        height = room.size[1]
        furniture = self.boxes[1:]
        samples = []
        for x, z, sx, sz in room.lights:
            for a in (-1 / 3, 0, 1 / 3):
                for b in (-1 / 3, 0, 1 / 3):
                    samples.append((np.array([x + a * sx, height - 0.01, z + b * sz]), sx * sz / 9))
        # Ambient occlusion directions: a cosine-weighted hemisphere about +z, turned to each normal.
        k = np.arange(24)
        golden = np.pi * (3 - np.sqrt(5))
        rad = np.sqrt((k + 0.5) / len(k))
        hemi = np.stack([rad * np.cos(k * golden), rad * np.sin(k * golden), np.sqrt(1 - rad**2)], 1)

        light, floor_direct = {}, None
        for key in keys:
            p, n, shape = self._face_points(key, 1 / LIGHT_PX)
            origin = p + n * 2e-3
            direct = np.zeros(len(p))
            for s, area in samples:
                v = s - origin
                d2 = (v**2).sum(1)
                d = np.sqrt(d2)
                cos_s = np.clip(v @ n / d, 0, None)
                cos_l = np.clip(v[:, 1] / d, 0, None)
                lit = cos_s * cos_l > 0
                if lit.any():
                    blocked = np.zeros(len(p), bool)
                    blocked[lit] = _blocked(origin[lit], v[lit] / d[lit, None], d[lit], furniture)
                    direct += np.where(blocked, 0, 2.0 * area * cos_s * cos_l / np.maximum(d2, 0.05))
            # Hemisphere about n: z of `hemi` goes along n.
            t1 = np.roll(n, 1)
            t2 = np.cross(n, t1)
            dirs = hemi[:, :1, None] * t1 + hemi[:, 1:2, None] * t2 + hemi[:, 2:3, None] * n  # 24 x 1 x 3
            occlusion = np.zeros(len(p))
            for direction in dirs[:, 0]:
                t = _nearest(origin, np.broadcast_to(direction, origin.shape), self.boxes)
                occlusion += np.clip(1 - t / 0.9, 0, 1)
            ao = 1 - 0.85 * occlusion / len(dirs)
            if key == (0, 1, 0):
                floor_direct = direct
            light[key] = (direct, ao, shape)

        ambient = 0.45 * np.median(floor_direct)
        return {key: (direct + ambient * ao).reshape(shape).astype(np.float32) for key, (direct, ao, shape) in light.items()}, floor_direct

    def render(self, center: np.ndarray, rotation: np.ndarray) -> np.ndarray:
        w, h, f = WIDTH * SUPERSAMPLE, HEIGHT * SUPERSAMPLE, FOCAL * SUPERSAMPLE
        u, v = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
        x, y = ((u - w / 2) / f).reshape(-1, 1), ((v - h / 2) / f).reshape(-1, 1)
        dirs = x * rotation[:, 0] + y * rotation[:, 1] + rotation[:, 2]  # rotation @ ray, without BLAS
        # In bands of rays, so a worker needs little memory (many render at once).
        colour = np.concatenate([self._shade(center, dirs[s : s + RAY_BAND]) for s in range(0, len(dirs), RAY_BAND)])
        image = colour.reshape(h, w, 3)
        return cv2.resize(image, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA).round().clip(0, 255).astype(np.uint8)

    def _shade(self, center: np.ndarray, dirs: np.ndarray) -> np.ndarray:
        """The colour each ray from `center` along `dirs` sees."""
        n = len(dirs)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / dirs
        best_t = np.full(n, np.inf)
        best_face = np.full(n, -1)
        for i, (lo, hi) in enumerate(self.boxes):
            t1, t2 = (lo - center) * inv, (hi - center) * inv
            tnear, tfar = np.minimum(t1, t2), np.maximum(t1, t2)
            if i == 0:
                t, axis, hit = tfar.min(1), tfar.argmin(1), np.ones(n, bool)
                side = dirs[np.arange(n), axis] > 0
            else:
                t, axis = tnear.max(1), tnear.argmax(1)
                hit = (t <= tfar.min(1)) & (t > 1e-6)
                side = dirs[np.arange(n), axis] < 0
            closer = hit & (t < best_t)
            best_t[closer] = t[closer]
            best_face[closer] = ((i * 3 + axis) * 2 + side)[closer]
        points = center + dirs * best_t[:, None]
        colour = np.zeros((n, 3), np.float32)
        for key in np.unique(best_face):
            face = self.faces.get(int(key))
            if face is None:
                continue
            sel = best_face == key
            tex = face.texture
            r = (points[sel, face.row_axis] - face.origin[0]) * PX - 0.5
            c = (points[sel, face.col_axis] - face.origin[1]) * PX - 0.5
            r0 = np.clip(np.floor(r).astype(int), 0, tex.shape[0] - 2)
            c0 = np.clip(np.floor(c).astype(int), 0, tex.shape[1] - 2)
            fr = np.clip(r - r0, 0, 1)[:, None]
            fc = np.clip(c - c0, 0, 1)[:, None]
            colour[sel] = (tex[r0, c0] * (1 - fr) * (1 - fc) + tex[r0 + 1, c0] * fr * (1 - fc) + tex[r0, c0 + 1] * (1 - fr) * fc + tex[r0 + 1, c0 + 1] * fr * fc)
        return colour


def _blocked(origin, dirs, tmax, boxes) -> np.ndarray:
    blocked = np.zeros(len(origin), bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / dirs
        for lo, hi in boxes:
            t1, t2 = (lo - origin) * inv, (hi - origin) * inv
            tn, tf = np.minimum(t1, t2).max(1), np.maximum(t1, t2).min(1)
            blocked |= (tn <= tf) & (tf > 1e-4) & (tn < tmax)
    return blocked


def _nearest(origin, dirs, boxes) -> np.ndarray:
    """Distance to the first surface along each ray (the room's walls end every ray)."""
    best = np.full(len(origin), np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / dirs
        for i, (lo, hi) in enumerate(boxes):
            t1, t2 = (lo - origin) * inv, (hi - origin) * inv
            tn, tf = np.nanmax(np.minimum(t1, t2), 1), np.nanmin(np.maximum(t1, t2), 1)
            t = tf if i == 0 else np.where((tn <= tf) & (tn > 1e-4), tn, np.inf)
            best = np.minimum(best, np.where(np.isnan(t), np.inf, t))
    return best


def camera_path(room: Room, num_frames: int = NUM_FRAMES):
    """The same camera walk for both layouts of a room."""
    if room.key in SEMINAR_WALKS:
        return SEMINAR_WALKS[room.key](num_frames)
    if room.key in DEMO_WALKS:
        return demo_walk_poses(room.key, num_frames)
    cx, cz = room.path.get("centre", (0.0, 0.0))
    radius = room.path.get("radius", 0.2 * min(room.size[0], room.size[2]))
    height = room.path.get("height", 1.5)
    return circular_camera_poses((cx, cz), radius, height, num_frames)


# --- furniture --------------------------------------------------------------------------------


def table(x, z, w, d, seed, h=0.75, top=None, legs=(0.25, 0.25, 0.27)) -> list[Box]:
    top = top or wood((0.62, 0.45, 0.3))
    leg = paint(legs, 0.02)
    boxes = [Box((x - w / 2, h - 0.04, z - d / 2), (x + w / 2, h, z + d / 2), top, seed)]
    for sx in (-1, 1):
        for sz in (-1, 1):
            lx, lz = x + sx * (w / 2 - 0.06), z + sz * (d / 2 - 0.06)
            boxes.append(Box((lx - 0.025, 0, lz - 0.025), (lx + 0.025, h - 0.04, lz + 0.025), leg, seed * 10 + 1))
    return boxes


def chair(x, z, seed, facing: str, colour=(0.18, 0.3, 0.5)) -> list[Box]:
    """Seat, back (on the side away from `facing`, one of +x -x +z -z) and a pedestal."""
    seat = fabric(colour)
    boxes = [Box((x - 0.23, 0.42, z - 0.23), (x + 0.23, 0.48, z + 0.23), seat, seed), Box((x - 0.04, 0, z - 0.04), (x + 0.04, 0.42, z + 0.04), paint((0.2, 0.2, 0.22)), seed * 10 + 1)]
    sign = 1 if facing[0] == "-" else -1
    if facing[1] == "x":
        bx = x + sign * 0.2
        boxes.append(Box((min(bx, bx + sign * 0.06), 0.48, z - 0.23), (max(bx, bx + sign * 0.06), 0.95, z + 0.23), seat, seed * 10 + 2))
    else:
        bz = z + sign * 0.2
        boxes.append(Box((x - 0.23, 0.48, min(bz, bz + sign * 0.06)), (x + 0.23, 0.95, max(bz, bz + sign * 0.06)), seat, seed * 10 + 2))
    return boxes


def sofa(x0, z0, x1, z1, seed, colour, back: str) -> list[Box]:
    cloth = fabric(colour)
    boxes = [Box((x0, 0.0, z0), (x1, 0.45, z1), cloth, seed)]
    t = 0.2
    if back == "z+":
        boxes += [Box((x0, 0.45, z1 - t), (x1, 0.85, z1), cloth, seed * 10 + 1), Box((x0, 0.45, z0), (x0 + t, 0.62, z1 - t), cloth, seed * 10 + 2), Box((x1 - t, 0.45, z0), (x1, 0.62, z1 - t), cloth, seed * 10 + 3)]
    elif back == "x-":
        boxes += [Box((x0, 0.45, z0), (x0 + t, 0.85, z1), cloth, seed * 10 + 1), Box((x0 + t, 0.45, z0), (x1, 0.62, z0 + t), cloth, seed * 10 + 2), Box((x0 + t, 0.45, z1 - t), (x1, 0.62, z1), cloth, seed * 10 + 3)]
    elif back == "x+":
        boxes += [Box((x1 - t, 0.45, z0), (x1, 0.85, z1), cloth, seed * 10 + 1), Box((x0, 0.45, z0), (x1 - t, 0.62, z0 + t), cloth, seed * 10 + 2), Box((x0, 0.45, z1 - t), (x1 - t, 0.62, z1), cloth, seed * 10 + 3)]
    return boxes


def plant(x, z, seed, size=0.5, height=1.3) -> list[Box]:
    return [
        Box((x - 0.17, 0, z - 0.17), (x + 0.17, 0.4, z + 0.17), paint((0.62, 0.35, 0.22), 0.05), seed),
        Box((x - size / 2, 0.4, z - size / 2), (x + size / 2, height, z + size / 2), foliage(), seed * 10 + 1),
    ]


# --- the rooms --------------------------------------------------------------------------------


def _seminar_room() -> Room:
    w, h, d = 7.0, 3.0, 5.6
    chairs_before = [(-1.0, -1.05, "+z"), (0.0, -1.05, "+z"), (1.0, -1.05, "+z"), (-1.0, 1.05, "-z"), (0.0, 1.05, "-z"), (1.0, 1.05, "-z")]
    chairs_after = [(-1.0, -1.05, "+z"), (0.0, -1.05, "+z"), (2.3, -1.6, "+z"), (-1.0, 1.05, "-z"), (-2.2, 1.9, "-z"), (1.0, 1.05, "-z")]

    def layout(chairs, bin_box):
        boxes = table(0, 0, 3.2, 1.3, seed=11)
        for k, (x, z, facing) in enumerate(chairs):
            boxes += chair(x, z, 100 + k, facing)
        boxes.append(Box((-3.5, 0, 0.6), (-3.12, 1.9, 2.4), books((0.45, 0.32, 0.2), front=(0, 1)), 21))
        boxes.append(Box((2.6, 0, 2.3), (3.5, 0.95, 2.8), cabinet((0.75, 0.78, 0.8), front=(2, 0)), 22))
        boxes += plant(3.05, -2.3, 23)
        boxes += bin_box
        return boxes

    return Room(
        key="seminar-room",
        size=(w, h, d),
        floor=planks((0.62, 0.45, 0.3)),
        ceiling=ceiling_tiles(),
        walls=paint((0.88, 0.87, 0.82)),
        decor=[
            Decor("z-", (-1.8, 1.8), (0.9, 2.1), whiteboard, 1),
            Decor("z-", (2.3, 3.0), (1.3, 2.2), poster, 2),
            Decor("z-", (-3.0, -2.3), (1.4, 2.0), picture, 3),
            Decor("x+", (-2.2, -0.6), (0.9, 2.4), window, 4),
            Decor("x+", (0.4, 2.0), (0.9, 2.4), window, 5),
            Decor("x+", (-2.0, -0.8), (0.25, 0.75), radiator, 6),
            Decor("x+", (0.6, 1.8), (0.25, 0.75), radiator, 7),
            Decor("z+", (1.2, 2.2), (0.0, 2.1), door, 8),
            Decor("z+", (-1.6, 0.4), (1.1, 2.1), noticeboard, 9),
            Decor("z+", (-2.9, -2.1), (1.3, 2.0), picture, 10),
            Decor("x-", (-2.3, -1.0), (1.3, 2.1), picture, 12),
            Decor("x-", (-0.4, -0.05), (2.2, 2.55), clock, 13),
        ],
        lights=[(-1.5, -1.2, 1.2, 0.3), (1.5, -1.2, 1.2, 0.3), (-1.5, 1.2, 1.2, 0.3), (1.5, 1.2, 1.2, 0.3)],
        before=layout(chairs_before, []),
        after=layout(chairs_after, [Box((2.7, 0, 0.3), (3.2, 0.6, 0.8), crate(), 31)]),
        seed=1,
        path={"radius": 0.9, "height": 1.55},
    )


def _lecture_hall() -> Room:
    w, h, d = 11.0, 3.6, 9.0
    rows = []
    for k, z in enumerate((-1.6, 0.0, 1.6, 3.2)):
        top = wood((0.66, 0.5, 0.33))
        panel = paint((0.55, 0.42, 0.3), 0.03)
        seat = fabric((0.5, 0.12, 0.12))
        rows += [
            Box((-3.6, 0.72, z - 0.25), (3.6, 0.76, z + 0.25), top, 200 + k),
            Box((-3.6, 0.0, z - 0.27), (3.6, 0.72, z - 0.24), panel, 210 + k),
            Box((-3.6, 0.42, z + 0.4), (3.6, 0.47, z + 0.8), seat, 220 + k),
            Box((-3.6, 0.47, z + 0.76), (3.6, 0.9, z + 0.82), seat, 230 + k),
            Box((-3.62, 0.0, z + 0.45), (-3.5, 0.42, z + 0.75), panel, 240 + k),
            Box((3.5, 0.0, z + 0.45), (3.62, 0.42, z + 0.75), panel, 250 + k),
        ]

    def layout(lectern_x, chair_there, boxes_new):
        boxes = list(rows)
        boxes.append(Box((lectern_x - 0.35, 0, -3.65), (lectern_x + 0.35, 1.1, -3.15), cabinet((0.5, 0.36, 0.24), front=(2, 1), drawers=1), 301))
        boxes += table(-2.0, -3.4, 1.8, 0.8, seed=302)
        if chair_there:
            boxes += chair(-2.0, -2.75, 303, "-z", colour=(0.15, 0.15, 0.18))
        boxes += plant(4.9, -3.9, 304, size=0.6, height=1.6)
        boxes += boxes_new
        return boxes

    return Room(
        key="lecture-hall",
        size=(w, h, d),
        floor=planks((0.55, 0.4, 0.27), width=0.2),
        ceiling=ceiling_tiles((0.92, 0.92, 0.9)),
        walls=paint((0.9, 0.88, 0.84)),
        decor=[
            Decor("z-", (-3.5, 0.5), (0.9, 2.4), blackboard, 41),
            Decor("z-", (0.8, 3.6), (1.0, 2.6), whiteboard, 42),
            Decor("z-", (-5.0, -4.2), (0.0, 2.2), door, 43),
            Decor("z-", (4.1, 4.9), (1.4, 2.4), poster, 44),
            Decor("x+", (-3.5, -1.7), (1.0, 2.9), window, 45),
            Decor("x+", (-1.0, 0.8), (1.0, 2.9), window, 46),
            Decor("x+", (1.5, 3.3), (1.0, 2.9), window, 47),
            Decor("x+", (-3.3, -1.9), (0.3, 0.8), radiator, 48),
            Decor("x+", (-0.8, 0.6), (0.3, 0.8), radiator, 49),
            Decor("x+", (1.7, 3.1), (0.3, 0.8), radiator, 50),
            Decor("x-", (-3.0, -1.6), (1.3, 2.4), picture, 51),
            Decor("x-", (-0.8, 0.8), (1.2, 2.5), poster, 52),
            Decor("x-", (1.6, 3.4), (1.2, 2.4), picture, 53),
            Decor("z+", (-4.0, -1.0), (1.1, 2.3), noticeboard, 54),
            Decor("z+", (-0.25, 0.25), (2.5, 3.0), clock, 55),
            Decor("z+", (1.0, 2.2), (1.3, 2.3), poster, 56),
            Decor("z+", (3.2, 4.0), (0.0, 2.2), door, 57),
        ],
        lights=[(x, z, 1.2, 0.3) for x in (-3.0, 0.0, 3.0) for z in (-2.5, 0.5, 3.0)],
        before=layout(1.6, True, []),
        after=layout(-0.2, False, [Box((3.6, 0, -3.9), (4.2, 0.5, -3.3), crate(), 311), Box((3.65, 0.5, -3.85), (4.15, 0.9, -3.4), crate((0.7, 0.55, 0.35)), 312)]),
        seed=2,
        path={"centre": (0.0, -0.4), "radius": 1.3, "height": 1.65},
    )


def _student_lounge() -> Room:
    w, h, d = 6.6, 2.8, 5.6
    boxes = []
    boxes += sofa(-1.4, 1.85, 1.4, 2.8, 401, (0.3, 0.38, 0.5), back="z+")
    boxes += sofa(-3.3, -0.9, -2.45, 0.9, 402, (0.62, 0.32, 0.22), back="x-")
    boxes += table(-0.1, 0.6, 1.2, 0.7, seed=403, h=0.42, top=wood((0.4, 0.28, 0.18)), legs=(0.3, 0.22, 0.15))
    boxes.append(Box((2.9, 0, -2.8), (3.3, 2.0, -0.8), books((0.85, 0.85, 0.82), front=(0, 0)), 404))
    boxes += plant(2.9, 2.4, 405, size=0.6, height=1.5)
    boxes += plant(-2.9, -2.4, 406, size=0.45, height=1.1)
    boxes.append(Box((0.8, 0, -2.8), (2.2, 0.9, -2.3), cabinet((0.35, 0.4, 0.33), front=(2, 1), drawers=2), 407))
    return Room(
        key="student-lounge",
        size=(w, h, d),
        floor=planks((0.7, 0.52, 0.34), width=0.14),
        ceiling=paint((0.93, 0.93, 0.91), 0.02),
        walls=paint((0.86, 0.82, 0.74)),
        decor=[
            Decor("floor", (-1.5, 1.3), (-0.6, 1.6), rug, 61),
            Decor("z+", (-1.6, -0.4), (1.2, 2.0), picture, 62),
            Decor("z+", (0.0, 1.4), (1.1, 2.1), picture, 63),
            Decor("z+", (1.9, 2.5), (1.4, 2.1), poster, 64),
            Decor("x-", (-2.4, -1.4), (1.2, 2.0), poster, 65),
            Decor("x-", (0.0, 1.4), (1.0, 2.0), picture, 66),
            Decor("x-", (1.9, 2.7), (0.0, 2.1), door, 67),
            Decor("z-", (-2.6, -0.4), (0.9, 2.4), window, 68),
            Decor("z-", (-2.4, -0.6), (0.25, 0.75), radiator, 69),
            Decor("z-", (0.9, 2.1), (1.2, 2.0), noticeboard, 70),
            Decor("x+", (0.0, 1.2), (1.1, 2.1), picture, 71),
            Decor("x+", (1.5, 1.85), (2.2, 2.55), clock, 72),
        ],
        lights=[(-1.5, 0.0, 0.6, 0.6), (1.5, 0.0, 0.6, 0.6), (0.0, -1.8, 0.6, 0.6), (0.0, 1.8, 0.6, 0.6)],
        before=boxes,
        after=boxes,
        seed=3,
        path={"centre": (0.2, -0.6), "radius": 0.85, "height": 1.5},
    )


def _event_tent() -> Room:
    w, h, d = 10.0, 3.2, 7.0
    cloth = fabric((0.96, 0.96, 0.94))

    def banquet(x, z, seed):
        return [Box((x - 0.9, 0, z - 0.4), (x + 0.9, 0.76, z + 0.4), cloth, seed)]

    def layout(tables, crates):
        boxes = []
        for k, (x, z) in enumerate(tables):
            boxes += banquet(x, z, 500 + k)
        boxes.append(Box((-4.9, 0, -2.0), (-4.3, 1.1, 2.0), wood((0.45, 0.3, 0.2)), 510))  # the bar
        for k, (x, z, y) in enumerate(crates):
            boxes.append(Box((x - 0.3, y, z - 0.25), (x + 0.3, y + 0.45, z + 0.25), crate(), 520 + k))
        boxes += plant(4.6, 3.1, 530, size=0.55, height=1.4)
        boxes += plant(4.6, -3.1, 531, size=0.55, height=1.4)
        return boxes

    tables_before = [(-2.0, -2.0), (1.0, -2.0), (-2.0, 2.0), (1.0, 2.0)]
    tables_after = [(-2.0, -2.0), (2.4, -0.6), (-2.0, 2.0), (2.2, 2.4)]
    crates_before = [(3.8, -2.6, 0.0), (3.8, -2.6, 0.45), (4.4, -2.6, 0.0)]
    crates_after = [(4.4, -2.6, 0.0)]
    return Room(
        key="event-tent",
        size=(w, h, d),
        floor=planks((0.5, 0.37, 0.25), width=0.22, length=2.4),
        ceiling=canvas((0.95, 0.94, 0.9), seam=1.2),
        walls=canvas(),
        decor=[
            Decor("x+", (-1.8, 1.8), (1.7, 2.6), banner((0.75, 0.15, 0.15), (0.97, 0.95, 0.9)), 81),
            Decor("z-", (-3.6, -1.6), (0.9, 2.2), window, 82),
            Decor("z-", (1.6, 3.6), (0.9, 2.2), window, 83),
            Decor("z+", (-3.6, -1.6), (0.9, 2.2), window, 84),
            Decor("z+", (1.6, 3.6), (0.9, 2.2), window, 85),
            Decor("x-", (-1.5, 1.5), (1.4, 2.4), banner((0.15, 0.3, 0.55), (0.95, 0.95, 0.92)), 86),
            Decor("z-", (-0.8, 0.8), (1.2, 2.2), poster, 87),
            Decor("z+", (-0.8, 0.8), (1.2, 2.2), noticeboard, 88),
            Decor("x+", (-3.2, -2.2), (0.0, 2.3), door, 89),
        ],
        lights=[(x, z, 0.5, 0.5) for x in (-3.0, 0.0, 3.0) for z in (-1.8, 1.8)],
        before=layout(tables_before, crates_before),
        after=layout(tables_after, crates_after),
        seed=4,
        path={"centre": (-0.4, 0.0), "radius": 1.1, "height": 1.6},
    )


ROOMS = {r.key: r for r in (_seminar_room(), _lecture_hall(), _student_lounge(), _event_tent())}
DEFAULT_ROOMS = list(ROOMS)
for key in SEMINAR_WALKS:
    ROOMS[key] = replace(ROOMS["seminar-room"], key=key)


# --- rendering and the pipeline ---------------------------------------------------------------

_job: dict = {}


def _render_one(i: int) -> None:
    scene, centers, rotations, out = _job["scene"], _job["centers"], _job["rotations"], _job["out"]
    rgb = scene.render(centers[i], rotations[i])
    cv2.imwrite(str(out / f"frame_{i:05d}.jpg"), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 92])


def check_clearance(room: Room, centers: np.ndarray, margin: float = 0.25) -> None:
    """Every camera inside the room and at least `margin` from the furniture of both layouts (a
    camera inside a box would film its inside)."""
    half = np.array([room.size[0] / 2, room.size[2] / 2])
    if (np.abs(centers[:, [0, 2]]) > half - margin).any() or (centers[:, 1] > room.size[1] - margin).any():
        raise ValueError(f"{room.key}: a camera is outside the room or too close to a wall")
    for box in room.before + room.after:
        lo, hi = np.asarray(box.lo) - margin, np.asarray(box.hi) + margin
        if ((centers > lo) & (centers < hi)).all(1).any():
            raise ValueError(f"{room.key}: a camera is within {margin} m of the box at {box.lo}-{box.hi}")


def render_room(room: Room, out: Path, workers: int = 12) -> None:
    centers, rotations = camera_path(room)
    check_clearance(room, centers)
    exposure = None
    for layout in ("before", "after"):
        target = out / room.key / layout
        if target.is_dir() and len(list(target.glob("*.jpg"))) == len(centers):
            continue
        target.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        scene = Scene(room, layout, exposure)
        exposure = scene.exposure  # the same camera settings for both recordings
        _job.update(scene=scene, centers=centers, rotations=rotations, out=target)
        with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("fork")) as pool:
            list(pool.map(_render_one, range(len(centers))))
        print(f"{room.key} {layout}: {len(centers)} frames in {time.time() - t0:.0f} s", flush=True)


def _submit(room: Room, out: Path, client, ids: dict) -> dict:
    """Upload the recordings not in `ids` yet and start processing them."""
    ids = dict(ids)
    for layout in ("before", "after"):
        if layout in ids:
            continue
        scan = client.post("/api/scans").raise_for_status().json()["id"]
        for frame in sorted((out / room.key / layout).glob("*.jpg")):
            client.post(f"/api/scans/{scan}/frames", files={"file": (frame.name, frame.read_bytes(), "image/jpeg")}).raise_for_status()
        client.post(f"/api/scans/{scan}/process").raise_for_status()
        ids[layout] = scan
        print(f"{room.key} {layout}: scan {scan} processing", flush=True)
    return ids


def _finish(room: Room, ids: dict, client) -> dict:
    """Wait for both reconstructions, then compare them."""
    for layout in ("before", "after"):
        state = _wait(client, f"/api/scans/{ids[layout]}", lambda s: s["status"] not in ("processing", "collecting"))
        if state["status"] != "ok":
            raise RuntimeError(f"{room.key} {layout}: {state['status']} {state.get('error')}")
    comparison = client.post("/api/comparisons", json={"before": ids["before"], "after": ids["after"]}).raise_for_status().json()["id"]
    result = _wait(client, f"/api/comparisons/{comparison}", lambda c: c["status"] != "processing")
    if result["status"] != "ok":
        raise RuntimeError(f"{room.key}: comparison {result['status']} {result.get('error')}")
    kinds = [c["kind"] for c in result["changes"]]
    print(f"{room.key}: done, changes {kinds}", flush=True)
    return {**ids, "comparison": comparison, "changes": {k: kinds.count(k) for k in ("moved", "missing", "new")}}


def check_alignment(key: str, ids: dict, data: Path) -> None:
    """How far a room's after_to_before is from the truth (both recordings on one known path):
    the comparison's own, and a fresh changes.alignment.align() of the same two models."""
    from changes.alignment import align
    from models import RoomModel

    centers, _ = camera_path(ROOMS[key])
    sb, rb, tb = fit_camera_path(data / "scans" / ids["before"], centers)
    sa, ra, ta = fit_camera_path(data / "scans" / ids["after"], centers)
    truth = (sa / sb, rb.T @ ra, rb.T @ (ta - tb) / sb)  # after -> metres -> before
    comparison = json.loads((data / "comparisons" / f"{ids['comparison']}.json").read_text())
    stored = comparison["after_to_before"]
    load = lambda scan: RoomModel.model_validate_json((data / "scans" / scan / "room_model.json").read_text())
    fresh = align(load(ids["before"]), load(ids["after"]))

    def error(scale, rotation, translation):
        cos = np.clip((np.trace(np.asarray(rotation).T @ truth[1]) - 1) / 2, -1, 1)
        return f"{np.degrees(np.arccos(cos)):.2f} deg, scale {100 * (scale / truth[0] - 1):+.1f}%, {100 * sb * np.linalg.norm(np.asarray(translation) - truth[2]):.1f} cm"

    print(f"{key}: {len(comparison['changes'])} changes; comparison {error(stored['scale'], stored['rotation'], stored['translation'])}; align() now {error(fresh.scale, fresh.rotation, fresh.translation)}")


def _wait(client, path, done, every: float = 3, limit: float = 3600) -> dict:
    start = time.time()
    while time.time() - start < limit:
        body = client.get(path).raise_for_status().json()
        if done(body):
            return body
        time.sleep(every)
    raise TimeoutError(path)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m reconstruction.demo_rooms", description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("render", "run", "check"))
    parser.add_argument("out", type=Path)
    parser.add_argument("--rooms", nargs="+", choices=ROOMS, default=DEFAULT_ROOMS)
    parser.add_argument("--api", default="http://localhost:8100")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    # The frames render in forked worker processes, one core each. OpenCV's thread pool must not
    # exist before the fork (a forked copy of it hangs), and render() keeps NumPy off BLAS.
    cv2.setNumThreads(1)
    manifest_path = args.out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
    if args.command == "check":
        for key in args.rooms:
            if "comparison" in manifest.get(key, {}):
                check_alignment(key, manifest[key], args.out.parent)
        return 0
    for key in args.rooms:
        render_room(ROOMS[key], args.out, args.workers)
    if args.command == "render":
        return 0

    import httpx

    client = httpx.Client(base_url=args.api, timeout=60)
    # Everything is submitted first: the API reconstructs one scan after the other.
    # A room in the manifest without a comparison keeps the scans it lists (e.g. its before scan
    # when only the after recording is filmed again).
    todo = [key for key in args.rooms if "comparison" not in manifest.get(key, {})]
    submitted = {key: _submit(ROOMS[key], args.out, client, manifest.get(key, {})) for key in todo}
    for key, ids in submitted.items():
        manifest[key] = _finish(ROOMS[key], ids, client)
        manifest_path.write_text(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
