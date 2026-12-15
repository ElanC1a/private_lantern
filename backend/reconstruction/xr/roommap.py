"""The phone's own map of the room, used on the server (WebXR pipeline only).

While filming, the AR mode builds a map of the room from WebXR's poses and depth, and from
the planes WebXR detects (`plane-detection`, where the phone has it): roomMap.js. At the end it
sends that map (`POST /api/xr/scans/{id}/map`, stored as `xr/room_map.json`). The server uses it
for two things the photos alone answer poorly:

1. **Cleaning:** points outside the room (seen through a window or a door, reflections in a
   mirror, depth noise under the floor) are dropped. The room is the outline of its walls, from
   WebXR's wall planes when they surround the walked path, else from the map's tall cells, and
   the walked path itself (the phone was in the room), plus a margin; the floor is the lowest large horizontal plane at least 1 m below the phone (not
   a desk top), or the map's lowest point.
2. **Is the scan complete:** the share of the walls the phone saw that the model has points on.
   Reported in `model_info.json` (`room`), shown in the AR mode.

Everything is in WebXR's world (metres, +y up), as the model is before `process_xr_scan` centres it.

xr/room_map.json (version 1):

    {
      "version": 1,
      "cell": 0.1,                                 metres, the top-down grid
      "floor_y": -1.4 or null,                     lowest point the phone's depth saw
      "cells": [[i, k, min_y, max_y, filmed], ...] grid cell i, k spans x in [i, i+1) * cell, z likewise
      "planes": [{"orientation": "vertical" | "horizontal", "polygon": [[x, y, z], ...]}, ...],
      "walls": [{"a": [x, z], "b": [x, z], "filmed": [0 | 1, ...]}, ...],   the phone's wall coverage
      "path": [[x, y, z], ...]                     where the phone was
    }
"""

import logging
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from scipy.spatial import ConvexHull, QhullError, cKDTree

log = logging.getLogger(__name__)

MAX_CELLS = 200_000
MAX_PLANES = 500
MAX_POLYGON = 200


class Plane(BaseModel):
    orientation: Literal["vertical", "horizontal"]
    polygon: list[tuple[float, float, float]] = Field(max_length=MAX_POLYGON)


class Wall(BaseModel):
    a: tuple[float, float]
    b: tuple[float, float]
    filmed: list[int] = Field(default_factory=list, max_length=1000)


class RoomMap(BaseModel):
    version: Literal[1] = 1
    cell: float = Field(0.1, gt=0, le=1)
    floor_y: float | None = None
    cells: list[tuple[int, int, float, float, int]] = Field(default_factory=list, max_length=MAX_CELLS)
    planes: list[Plane] = Field(default_factory=list, max_length=MAX_PLANES)
    walls: list[Wall] = Field(default_factory=list, max_length=MAX_PLANES)
    path: list[tuple[float, float, float]] = Field(default_factory=list, max_length=100_000)


@dataclass(frozen=True)
class RoomOptions:
    wall_height: float = 1.2
    """A map cell is a wall (or tall furniture) when it has points this far above the floor."""
    sectors: int = 16
    surround_sectors: int = 13
    """WebXR's wall planes are trusted over the map's cells only when they surround the walked
    path: this many of `sectors` directions around its middle have a wall (as roomMap.js judges
    "the walls surround the walk"). A few planes on one side outline a corner, not the room."""
    floor_below_eye: float = 0.8
    """A horizontal plane is a floor candidate only this far below the phone's median height:
    phones are filmed with at 1.1–1.6 m, so desks and tables (0.7–0.8 m) are less far below."""
    floor_share: float = 0.25
    """The floor is the lowest horizontal plane with at least this share of the largest one's area."""
    margin: float = 0.3
    """Metres outside the walls' outline that still count as the room (walls are not exact)."""
    below_floor: float = 0.15
    """Points further below the floor than this are noise or reflections."""
    max_removed: float = 0.4
    """If cleaning would drop more than this share of the points, the map is wrong: keep them all."""
    covered_within: float = 0.15
    """A wall spot counts as in the model when a model point is this close (top-down)."""


@dataclass(frozen=True)
class RoomBounds:
    """The room as the phone saw it: floor height and the outline of its walls (top-down)."""

    floor_y: float | None
    walls: np.ndarray
    """n x 2: x, z of spots on the walls, every few centimetres."""
    source: Literal["planes", "map"]
    hull: ConvexHull | None

    def inside(self, xyz: np.ndarray, options: RoomOptions = RoomOptions()) -> np.ndarray:
        """Which points are in the room (bool per point)."""
        keep = np.ones(len(xyz), bool)
        if self.hull is not None:
            # Each hull facet: normal . p + offset <= 0 inside, normals of unit length.
            distance = xyz[:, [0, 2]] @ self.hull.equations[:, :2].T + self.hull.equations[:, 2]
            keep &= distance.max(axis=1) <= options.margin
        if self.floor_y is not None:
            keep &= xyz[:, 1] >= self.floor_y - options.below_floor
        return keep

    def coverage(self, xyz: np.ndarray, options: RoomOptions = RoomOptions()) -> float | None:
        """Share of the wall spots with a model point within `covered_within` (top-down)."""
        if not len(self.walls) or not len(xyz):
            return None
        distance, _ = cKDTree(xyz[:, [0, 2]]).query(self.walls, distance_upper_bound=options.covered_within)
        return float(np.mean(np.isfinite(distance)))


def bounds(room: RoomMap, options: RoomOptions = RoomOptions()) -> RoomBounds | None:
    """Floor and walls from the map: WebXR's planes when they surround the walked path, else the
    map's tall cells. None when the map says too little to outline a room."""
    floor_y = _floor(room, options)
    walls, source = _plane_walls(room, options), "planes"
    if walls is None:
        walls, source = _cell_walls(room, floor_y, options), "map"
    if walls is None or len(walls) < 3:
        return None
    try:
        ConvexHull(walls)
    except QhullError:  # all on one line: one wall seen, no outline
        return RoomBounds(floor_y=floor_y, walls=walls, source=source, hull=None)
    # The phone was in the room: the walls seen are often only those it faced, and without the
    # walked path the outline cut off the side of the room behind it.
    path = np.array(room.path, dtype=np.float64).reshape(-1, 3)[:, [0, 2]]
    hull = ConvexHull(np.concatenate([walls, path]))
    return RoomBounds(floor_y=floor_y, walls=walls, source=source, hull=hull)


def clean(xyz: np.ndarray, room: RoomBounds, options: RoomOptions = RoomOptions()) -> np.ndarray:
    """Which of these points to keep (bool per point): all of them if the room would lose too many."""
    keep = room.inside(xyz, options)
    if len(xyz) and 1 - keep.mean() > options.max_removed:
        log.warning("room map would remove %.0f%% of the points; not cleaning", 100 * (1 - keep.mean()))
        return np.ones(len(xyz), bool)
    return keep


def _floor(room: RoomMap, options: RoomOptions = RoomOptions()) -> float | None:
    """The floor: the lowest large horizontal plane at least `floor_below_eye` below the phone,
    else the map's lowest point (on real scans often far below the floor: depth noise, so it
    hardly cuts). Large: at least `floor_share` of the largest such plane's area, so the small
    planes WebXR also finds a little below the floor do not count, but the lowest tier of a
    lecture hall does (until 7 Dec 2026 the largest plane was taken, and in a tiered hall the
    front rows below a middle tier were cut away)."""
    if room.path:
        eye = float(np.median([p[1] for p in room.path]))
        candidates = []
        for plane in room.planes:
            if plane.orientation != "horizontal" or len(plane.polygon) < 3:
                continue
            polygon = np.array(plane.polygon)
            y = float(np.median(polygon[:, 1]))
            area = _area(polygon[:, [0, 2]])
            if y < eye - options.floor_below_eye and area > 0.5:  # m², smaller planes are steps or stools
                candidates.append((y, area))
        if candidates:
            largest = max(area for _, area in candidates)
            return min(y for y, area in candidates if area >= options.floor_share * largest)
    return room.floor_y


def _plane_walls(room: RoomMap, options: RoomOptions) -> np.ndarray | None:
    """Spots every 5 cm along the bottom edge (top-down) of each vertical plane; None unless
    they surround the walked path."""
    spots = []
    for plane in room.planes:
        if plane.orientation != "vertical" or len(plane.polygon) < 2:
            continue
        xz = np.array(plane.polygon)[:, [0, 2]]
        # A wall plane seen from above is a line: its two extremes along the main direction.
        centred = xz - xz.mean(axis=0)
        direction = np.linalg.svd(centred, full_matrices=False)[2][0]
        along = centred @ direction
        a, b = xz[np.argmin(along)], xz[np.argmax(along)]
        length = float(np.linalg.norm(b - a))
        if length < 0.3:
            continue
        steps = np.linspace(0, 1, max(2, int(length / 0.05) + 1))[:, None]
        spots.append(a + steps * (b - a))
    if not spots or not _surrounds(np.concatenate(spots), room.path, options):
        return None
    return np.concatenate(spots)


def _surrounds(spots: np.ndarray, path: list, options: RoomOptions) -> bool:
    """Do these wall spots (x, z) lie in at least `surround_sectors` of the `sectors` directions
    around the middle of the walked path? (Without a path there is nothing to surround.)"""
    if not path:
        return False
    centre = np.array(path, dtype=np.float64)[:, [0, 2]].mean(axis=0)
    angle = np.arctan2(spots[:, 0] - centre[0], -(spots[:, 1] - centre[1]))
    sector = np.minimum(options.sectors - 1, ((angle + np.pi) / (2 * np.pi) * options.sectors).astype(int))
    return len(np.unique(sector)) >= options.surround_sectors


def _cell_walls(room: RoomMap, floor_y: float | None, options: RoomOptions) -> np.ndarray | None:
    if not room.cells:
        return None
    cells = np.array(room.cells, dtype=np.float64)
    floor = floor_y if floor_y is not None else float(cells[:, 2].min())
    tall = cells[cells[:, 3] > floor + options.wall_height]
    if len(tall) < 3:
        return None
    return (tall[:, :2] + 0.5) * room.cell


def _area(xz: np.ndarray) -> float:
    """Area of a polygon (top-down), shoelace formula."""
    x, z = xz[:, 0], xz[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(z, 1)) - np.dot(z, np.roll(x, 1))))
