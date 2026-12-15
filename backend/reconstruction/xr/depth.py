"""Dense surface points from the phone's depth maps (the WebXR `depth-sensing` feature).

Phone depth is coarse (about 160 x 90) and noisy (centimetres at 1 m, much more at 4 m), but it is
in metres and it has values on blank walls, where SIFT finds nothing to triangulate. One depth map
alone is too noisy to use; dozens of them averaged along their viewing rays are not. That is a
truncated signed distance field (TSDF, as in KinectFusion):

1. every depth pixel votes, along its ray, for "free space" in front of the measured surface and
   "behind the surface" after it, within `truncation`, into a grid of `voxel`-sized cells,
   weighted by how much depth at that distance can be trusted (the grid is sparse, `_BlockGrid`:
   only blocks of cells some depth pixel votes for take memory);
2. the surface is where the averaged vote changes sign between two neighbouring cells that
   enough depth pixels voted for (`min_weight`) or enough frames saw (`min_views`): one point
   there, interpolated, with the vote's gradient as normal. For the second, each frame counts
   once however many of its pixels hit the cell (neighbouring depth pixels are smoothed together,
   so they are not independent measurements), and the frames must agree (4.);
3. a point that other frames see through (their depth there is clearly further away) more often
   than they see it is dropped: a wrong depth value makes a ghost surface in the free space in
   front of the camera, and only the votes near the surface (2.) cannot outvote it;
4. a point from cells with few votes (below `min_weight`) whose votes disagree too much is
   dropped: the spread of the votes (signed distances) there, over the square root of the number
   of frames, is the standard error of the surface position; it must be within `precision`, or
   `relative_precision` of the nearest distance a frame saw it from (far depth is noisier: a far
   wall is kept a little rougher rather than not at all, a ghost or an edge where the frames
   disagree is not);
5. each point gets the median colour of the frames that see it.

Optically hard surfaces (black, glossy, shiny, sunlit) get depth that disagrees between frames, and
far or briefly filmed ones get few votes, so the rule above drops them and the model has holes
there. With `tiers` (the default), what it drops fills those holes, marked as less certain, by one
rule in three tiers:

| tier        | `point_tiers` | cells (2.)                  | standard error   | see-through tolerance (3.) | only where no point of an earlier tier is within |
|-------------|---|-----------------------------|------------------|-----------------------------|---------------|
| core        | 0 | `min_weight` or `min_views` | `precision` (4.) | `truncation`                | -             |
| gap         | 1 | `min_weight` or `min_views` | `gap_precision`  | `see_through` x `gap_precision`  | `gap_radius`  |
| last resort | 2 | `last_views`                | `last_precision` | `see_through` x `last_precision` | `last_radius` |

The core tier is the rule above, unchanged: without tiers the points are exactly its points, and
with them its points come first, the same ones. For the other two the standard error is measured on
the depth maps (`_standard_error`): how far, on average, the frames whose depth is near the point
(`window`) put the surface from it, and their spread over the square root of their number, with a
prior for the phone's noise at that distance (`noise`). The see-through rule (3.) applies to every
tier, with a tolerance that grows with the tier's error bound: on a lecture hall's black seats the
frames' depth disagrees by 10-30 cm, and the core tier's tolerance counts most of them as seeing
through a surface that is there (HG E5: half of its holes). The radius keeps a tier from
thickening a surface an earlier tier has: it only fills holes. Every point carries its tier and its
standard error (`DepthCloud`), which room_model.json passes on (`point_tiers`, `point_errors`), for
the comparison and the viewer.

Depth the phone does not measure at all (glass, very dark, out of range) stays a hole.

The poses are WebXR's, or better the drift-corrected ones from triangulate.py.
"""

import logging
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .capture import XrFrame

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DepthOptions:
    voxel: float = 0.03
    """Grid cell size in metres."""
    truncation: float = 0.12
    """How far in front of and behind each measured surface a depth pixel votes, in metres."""
    max_depth: float = 6.0
    """Depth further away is ignored. ARCore's reaches about 8 m, but beyond 6 m it added little
    (simulated halls) and nearly doubled the fusion time of a real 20 m hall (77 → 130 s). The phone
    draws its dots with the same limit (MAX_DEPTH in frontend/src/components/xr/capture.js): change
    both together."""
    min_weight: float = 4.0
    """Votes that make a cell count on their own (one vote ~ one depth pixel at 1 m): close
    surfaces many pixels hit. Up to 7 Dec 2026 the only rule; it lets almost nothing past 3 m in."""
    min_views: int = 3
    """Or: frames a cell needs to have seen (the fewest whose spread says something; more drops
    most of a short scan's walls), if its votes agree (`precision`)."""
    precision: float = 0.02
    """Largest standard error of a point's surface position (metres)..."""
    relative_precision: float = 0.005
    """...or this share of the nearest distance a frame saw it from, if more (0.5%: 3 cm at 6 m)."""
    max_points: int = 200_000
    """At most this many points, the core tier first."""
    tiers: bool = True
    """Fill the holes the rule above leaves with the gap and last-resort tiers (see the module
    docstring). False: the core tier only, exactly the points of the rule before 8 Dec 2026."""
    gap_precision: float = 0.10
    """Gap tier: largest standard error (metres)..."""
    gap_radius: float = 0.10
    """...where no core point is this close (metres)."""
    last_views: int = 2
    """Last-resort tier: frames a cell needs to have seen... (1: every frame's far depth that
    nothing contradicts became a point; on real scans streaks of them, many outside the room or
    below the floor: HG E5 2.5 times the points, 20 times those below the floor, for 0.4 points of
    the depth covered)"""
    last_precision: float = 0.25
    """...largest standard error (metres)..."""
    last_radius: float = 0.25
    """...where no core or gap point is this close (metres)."""
    see_through: float = 2.0
    """A tier's see-through tolerance: this many times its largest standard error, at least
    `truncation` (the core tier's): 20 cm for the gap tier, 50 cm for the last resort."""
    window: float = 0.5
    """Gap and last-resort tiers: the frames whose depth is within this of a point (metres) say
    where the surface is (`_standard_error`); twice the largest error, so a point off the surface
    the frames measured by up to that much is seen to be off."""
    noise: tuple[float, float] = (0.02, 0.03)
    """One frame's depth error at distance d, a + b d (metres), its pose error included: what a
    point few frames confirm is off by at least. (Consecutive frames of HG E5 differ by 3 cm up
    to 2 m, 6 cm at 2-3 m, 13 cm at 3-4 m; the simulated phone's noise is 4 cm at 2 m, 12 at 4,
    24 at 6.)"""


@dataclass(frozen=True)
class DepthFrame:
    frame: XrFrame
    world_from_camera: np.ndarray
    """3 x 4 pose to fuse with (WebXR's or a refined one)."""
    depth: np.ndarray
    """float32 metres, 0 = unknown, same view as the photo (any resolution)."""
    image: np.ndarray | None = None
    """The photo (BGR), for colours."""


@dataclass(frozen=True)
class DepthCloud:
    xyz: np.ndarray
    rgb: np.ndarray
    normals: np.ndarray
    errors: np.ndarray | None = None
    """N float32: standard error of each point's position (metres), see `_standard_error`."""
    tiers: np.ndarray | None = None
    """N uint8: 0 core, 1 gap, 2 last resort (`DepthOptions.tiers`). The points are in this order."""


CORE, GAP, LAST = 0, 1, 2


def fuse_depth(frames: list[DepthFrame], options: DepthOptions = DepthOptions()) -> DepthCloud:
    """Surface points (metres, in the poses' world) from all depth maps."""
    empty = DepthCloud(np.zeros((0, 3)), np.zeros((0, 3), np.uint8), np.zeros((0, 3), np.float32), np.zeros(0, np.float32), np.zeros(0, np.uint8))
    rays = [_rays(f, options.max_depth) for f in frames]
    if not any(len(r[1]) for r in rays):
        return empty
    xyz, normals, error, invalid, grid = _surface(rays, options)
    del rays
    tier = np.full(len(xyz), -1, np.int8)
    errors = np.zeros(len(xyz), np.float32)

    core = np.flatnonzero(~invalid)  # between two cells of 2.: all of them without tiers
    seen = _sightings(xyz[core], frames, options.truncation)
    allowed = np.maximum(options.precision, options.relative_precision * seen.distance)
    keep = (seen.through <= seen.agree) & (error[core] <= allowed)
    tier[core[keep]] = CORE
    errors[core[keep]] = _standard_error(seen, options.noise)[keep]
    if options.tiers:
        for level, candidates, precision, radius in ((GAP, ~invalid, options.gap_precision, options.gap_radius),
                                                     (LAST, None, options.last_precision, options.last_radius)):
            placed = tier >= 0
            index = np.flatnonzero(~placed if candidates is None else candidates & ~placed)
            if placed.any() and len(index):
                nearest, _ = cKDTree(xyz[placed]).query(xyz[index], distance_upper_bound=radius)
                index = index[nearest > radius]  # inf: none within
            seen = _sightings(xyz[index], frames, max(options.truncation, options.see_through * precision), options.window)
            standard = _standard_error(seen, options.noise)
            keep = (seen.agree > 0) & (seen.through <= seen.agree) & (standard <= precision)
            tier[index[keep]] = level
            errors[index[keep]] = standard[keep]

    keep = _cap(tier, options.max_points)
    xyz, normals, errors, tier = xyz[keep], normals[keep], errors[keep], tier[keep].astype(np.uint8)
    rgb = _colours(xyz, frames, options.truncation)
    log.info("fused %d depth maps into %d surface points (grid %s, %d blocks of %d^3 cells allocated), %s per tier", len(frames), len(xyz),
             grid.shape.tolist(), grid.count, BLOCK, np.bincount(tier, minlength=3).tolist())
    return DepthCloud(xyz, rgb, normals.astype(np.float32), errors, tier)


def _surface(rays: list[tuple[np.ndarray, np.ndarray, np.ndarray]], options: DepthOptions):
    """Steps 1 and 2 of the module docstring: the zero crossings of the averaged votes (points,
    normals), each one's standard error from the votes, whether it is outside the cells of 2.
    (`invalid`), and the grid."""
    surface = np.concatenate([origin + dirs * depth[:, None] for origin, dirs, depth in rays if len(depth)])
    lo = np.percentile(surface, 0.5, axis=0) - 2 * options.truncation
    hi = np.percentile(surface, 99.5, axis=0) + 2 * options.truncation
    del surface
    grid = _BlockGrid(np.ceil((hi - lo) / options.voxel).astype(np.int64) + 1)

    steps = np.arange(-options.truncation, options.truncation + 1e-9, options.voxel / 2)
    for origin, dirs, depth in rays:
        if not len(depth):
            continue
        w = 1.0 / np.maximum(depth, 0.5) ** 2  # depth noise grows about with its square
        seen = []
        for offset in steps:
            points = origin + dirs * (depth + offset)[:, None]
            cell = np.floor((points - lo) / options.voxel).astype(np.int64)
            inside = np.all((cell >= 0) & (cell < grid.shape), axis=1)
            vote = np.clip(-offset / options.truncation, -1, 1)  # +1 in front of the surface, -1 behind
            unique, inverse = np.unique(grid.allocate(cell[inside]), return_inverse=True)
            grid.tsdf[unique] += np.bincount(inverse, weights=w[inside] * vote).astype(np.float32)
            grid.weight[unique] += np.bincount(inverse, weights=w[inside]).astype(np.float32)
            grid.squares[unique] += np.bincount(inverse, weights=w[inside] * vote**2).astype(np.float32)
            seen.append(unique)
        if seen:
            grid.views[np.unique(np.concatenate(seen))] += 1

    tsdf, weight, squares, views = grid.take()
    with np.errstate(invalid="ignore", divide="ignore"):
        value = np.where(weight > 0, tsdf / weight, 0).astype(np.float32)
        # standard error of the surface position in each cell, metres
        spread = np.sqrt(np.maximum(np.where(weight > 0, squares / weight, 0) - value**2, 0)) * options.truncation
        error = (spread / np.sqrt(np.maximum(views, 1))).astype(np.float32)
    strong = weight >= options.min_weight
    error[strong] = 0  # enough votes on their own
    valid = strong | (views >= options.min_views)
    cells = (views >= options.last_views) | valid if options.tiers else valid
    del tsdf, weight, squares, views, spread, strong
    xyz, normals, (error, invalid) = _zero_crossings(grid, value, cells, (error, ~valid), lo, options.voxel)
    return xyz, normals, error, invalid, grid


def _cap(tier: np.ndarray, max_points: int) -> np.ndarray:
    """Indices of the placed points (tier >= 0), core first, then gap, then last resort, each in
    its order; at most `max_points`, drawn at random from the first tier that does not fit."""
    out = []
    for level in (CORE, GAP, LAST):
        index = np.flatnonzero(tier == level)
        room = max_points - sum(len(i) for i in out)
        if len(index) > room:
            pick = np.random.default_rng(0).choice(len(index), room, replace=False)
            out.append(index[pick] if level == CORE else index[np.sort(pick)])  # (core: as before tiers)
            break
        out.append(index)
    return np.concatenate(out) if out else np.zeros(0, np.int64)


def _standard_error(seen: "_Sightings", noise: tuple[float, float]) -> np.ndarray:
    """Standard error (metres) of each point from the depth of the frames that measured it (within
    the window of `_sightings`): how far they put the surface from the point on average (a point
    off the surface they measured is off by that much), and their spread over the square root of
    their number, with one more frame's worth of the phone's noise at that distance (`noise`), so
    a point one frame saw is off by about that noise, not exact."""
    n = np.maximum(seen.count, 1)
    bias = seen.total / n
    prior = noise[0] + noise[1] * seen.distance
    variance = (np.maximum(seen.squares - n * bias**2, 0) + prior**2) / n  # of one frame's depth
    return np.sqrt(bias**2 + variance / n).astype(np.float32)


def _rays(frame: DepthFrame, max_depth: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Camera centre, world ray per valid depth pixel (scaled so the camera z is 1) and its depth."""
    depth = frame.depth
    h, w = depth.shape
    f = frame.frame
    sx, sy = w / f.width, h / f.height  # the depth map's pixels in the photo's lens
    v, u = np.nonzero((depth > 0) & (depth <= max_depth))
    x = ((u + 0.5) / sx - f.principal_point[0]) / f.focal[0]
    y = ((v + 0.5) / sy - f.principal_point[1]) / f.focal[1]
    rotation, centre = frame.world_from_camera[:, :3], frame.world_from_camera[:, 3]
    dirs = np.stack([x, y, np.ones_like(x)], axis=1) @ rotation.T
    return centre, dirs, depth[v, u].astype(np.float64)


BLOCK = 8
"""Edge of the blocks the grid is allocated in, in cells (8: 24 cm at 3 cm). A power of two."""
_BITS = BLOCK.bit_length() - 1


class _BlockGrid:
    """The cells of a box (`shape` cells from its corner), allocated in blocks of `BLOCK`^3 only
    where a depth pixel votes: a sparse grid with the dense grid's cells, numbers and sums.

    Until 8 Dec 2026 fusion allocated the whole box, which grows with the room's volume, not its
    surfaces: a 30 x 9 x 16 m lecture hall (stuz2 fd9aba47) took 160 million cells and 4-7 GB, of
    which 8 million were ever voted for. A block is found by its number in the box's grid of blocks
    (`table`, 4 bytes per 512 cells: 1.2 MB there), so the sums take memory with the surfaces seen.
    A cell's sums are made from the same votes in the same order as in the dense grid, so they are
    the same numbers."""

    def __init__(self, shape: np.ndarray):
        self.shape = np.asarray(shape, np.int64)
        self.blocks = -(-self.shape // BLOCK)
        self.table = np.full(int(np.prod(self.blocks)), -1, np.int32)
        """Slot of each block of the box, -1 if not allocated."""
        self.slot_keys = np.zeros(0, np.int64)
        """The block in each slot."""
        self.count = 0
        self.tsdf = np.zeros(0, np.float32)
        self.weight = np.zeros(0, np.float32)
        self.squares = np.zeros(0, np.float32)  # weighted sum of the squared votes, for their spread
        self.views = np.zeros(0, np.uint16)

    def _split(self, cells: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Block number and the cell's number inside its block, for cells (N x 3, inside the box)."""
        x, y, z = cells.T
        key = ((x >> _BITS) * self.blocks[1] + (y >> _BITS)) * self.blocks[2] + (z >> _BITS)
        mask = BLOCK - 1
        return key, ((x & mask) << (2 * _BITS)) | ((y & mask) << _BITS) | (z & mask)

    def allocate(self, cells: np.ndarray) -> np.ndarray:
        """Storage index of each cell (N x 3, inside the box), allocating the blocks not there yet."""
        key, local = self._split(cells)
        slot = self.table[key]
        missing = slot < 0
        if missing.any():
            new = np.unique(key[missing])
            self.table[new] = self.count + np.arange(len(new))
            self.slot_keys = np.concatenate([self.slot_keys, new])
            self.count += len(new)
            self._grow(self.count * BLOCK**3)
            slot = self.table[key]
        return slot.astype(np.int64) * BLOCK**3 + local

    def _grow(self, size: int) -> None:
        if size <= len(self.tsdf):
            return
        capacity = max(size, 2 * len(self.tsdf))
        for name in ("tsdf", "weight", "squares", "views"):
            old = getattr(self, name)
            grown = np.zeros(capacity, old.dtype)
            grown[: len(old)] = old
            setattr(self, name, grown)

    def take(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """The sums of the allocated cells (tsdf, weight, squares, views), handed over: the grid
        keeps only where its blocks are."""
        size = self.count * BLOCK**3
        sums = tuple(getattr(self, name)[:size] for name in ("tsdf", "weight", "squares", "views"))
        self.tsdf = self.weight = self.squares = self.views = None
        return sums

    def index(self, cells: np.ndarray) -> np.ndarray:
        """Storage index of each cell (N x 3, any), -1 outside the box or in no allocated block."""
        inside = np.all((cells >= 0) & (cells < self.shape), axis=1)
        out = np.full(len(cells), -1, np.int64)
        key, local = self._split(cells[inside])
        slot = self.table[key].astype(np.int64)
        out[inside] = np.where(slot >= 0, slot * BLOCK**3 + local, -1)
        return out

    def cells(self, index: np.ndarray) -> np.ndarray:
        """The cell (N x 3) at each storage index."""
        block = np.stack(np.unravel_index(self.slot_keys[index // BLOCK**3], self.blocks), axis=1)
        return block * BLOCK + np.stack(np.unravel_index(index % BLOCK**3, (BLOCK,) * 3), axis=1)


def _zero_crossings(grid: _BlockGrid, value: np.ndarray, valid: np.ndarray, cells: tuple[np.ndarray, ...], lo: np.ndarray,
                    voxel: float) -> tuple[np.ndarray, np.ndarray, tuple[np.ndarray, ...]]:
    """Points where the averaged vote crosses from free space (+) to behind a surface (-) between
    two neighbouring valid cells, the normals there (towards free space), and for each array in
    `cells` the larger of its values in the two cells. `value`, `valid` and `cells` are per storage
    index of `grid`; a cell in no allocated block has the value 0 (no votes). The points come in
    the order of the dense grid (by axis, then by cell), as before the grid was sparse."""
    candidates = np.flatnonzero(valid)
    at = grid.cells(candidates)
    points, normals, values = [], [], [[] for _ in cells]
    for axis in range(3):
        step = np.eye(3, dtype=np.int64)[axis]
        a = candidates
        b = grid.index(at + step)
        both = b >= 0
        a, b, cell_a = a[both], b[both], at[both]
        both = valid[b]
        a, b, cell_a = a[both], b[both], cell_a[both]
        va, vb = value[a], value[b]
        crossing = (np.sign(va) != np.sign(vb)) & (np.abs(va - vb) > 0.2) & (np.abs(va - vb) < 1.9)
        if not crossing.any():
            continue
        order = np.argsort(np.ravel_multi_index(cell_a[crossing].T, grid.shape), kind="stable")  # the dense grid's order
        a, b, idx = a[crossing][order], b[crossing][order], cell_a[crossing][order]
        va, vb = value[a], value[b]
        t = va / (va - vb)
        position = lo + (idx + 0.5) * voxel
        position[:, axis] += t * voxel
        points.append(position)
        g = _gradient(grid, value, idx) + _gradient(grid, value, idx + step)
        normals.append(g / (np.linalg.norm(g, axis=1, keepdims=True) + 1e-9))
        for out, cell in zip(values, cells):
            out.append(np.maximum(cell[a], cell[b]))
    if not points:
        return np.zeros((0, 3)), np.zeros((0, 3)), tuple(np.zeros(0, cell.dtype) for cell in cells)
    return np.concatenate(points), np.concatenate(normals), tuple(np.concatenate(v) for v in values)


def _gradient(grid: _BlockGrid, value: np.ndarray, at: np.ndarray) -> np.ndarray:
    """`np.gradient` of the dense grid's values at the cells `at` (N x 3, float32): central
    differences, one-sided on the box's faces."""
    def value_at(cells):
        index = grid.index(cells)
        return np.where(index >= 0, value[np.maximum(index, 0)], np.float32(0))

    out = np.empty(at.shape, np.float32)
    for axis in range(3):
        step = np.eye(3, dtype=np.int64)[axis]
        here, before, after = value_at(at), value_at(at - step), value_at(at + step)
        first, last = at[:, axis] == 0, at[:, axis] == grid.shape[axis] - 1
        out[:, axis] = np.where(first, (after - here) / 1.0, np.where(last, (here - before) / 1.0, (after - before) / 2.0))
    return out


def _project(frame: DepthFrame, xyz: np.ndarray):
    """For the points inside the frame's picture: their indices, pixel (u, v) in the photo, depth
    from the camera, and the depth map's value there (0 = unknown)."""
    f = frame.frame
    rotation, centre = frame.world_from_camera[:, :3], frame.world_from_camera[:, 3]
    local = (xyz - centre) @ rotation
    z = local[:, 2]
    front = np.flatnonzero(z > 0.1)
    u = f.focal[0] * local[front, 0] / z[front] + f.principal_point[0]
    v = f.focal[1] * local[front, 1] / z[front] + f.principal_point[1]
    inside = (u >= 0) & (v >= 0) & (u < f.width) & (v < f.height)
    index, u, v, z = front[inside], u[inside], v[inside], z[front][inside]
    dh, dw = frame.depth.shape
    measured = frame.depth[np.clip((v * dh / f.height).astype(int), 0, dh - 1), np.clip((u * dw / f.width).astype(int), 0, dw - 1)]
    return index, u, v, z, measured


@dataclass(frozen=True)
class _Sightings:
    """What the frames' depth says about each of some points (arrays, one value per point)."""

    agree: np.ndarray
    """frames that see it: their depth is within the tolerance"""
    through: np.ndarray
    """frames that see through it: their depth is further by more than the tolerance"""
    distance: np.ndarray
    """the nearest distance a frame that sees it sees it from (0 if none)"""
    count: np.ndarray
    total: np.ndarray
    squares: np.ndarray
    """frames whose depth is within the window, and the sum and the sum of squares of the
    differences of their depth from the point's (metres, + further)"""


def _sightings(xyz: np.ndarray, frames: list[DepthFrame], tolerance: float, window: float | None = None) -> _Sightings:
    """How the frames' depth maps see each point (`_Sightings`); the residuals within `window`
    (default: the tolerance)."""
    window = tolerance if window is None else window
    agree = np.zeros(len(xyz), np.int32)
    through = np.zeros(len(xyz), np.int32)
    nearest = np.full(len(xyz), np.inf)
    count = np.zeros(len(xyz), np.int32)
    total = np.zeros(len(xyz))
    squares = np.zeros(len(xyz))
    for frame in frames:
        index, _, _, z, measured = _project(frame, xyz)
        known = measured > 0
        difference = measured - z
        agrees = known & (np.abs(difference) < tolerance)
        np.add.at(agree, index[agrees], 1)
        np.minimum.at(nearest, index[agrees], z[agrees])
        np.add.at(through, index[known & (measured > z + tolerance)], 1)
        near = known & (np.abs(difference) < window)
        np.add.at(count, index[near], 1)
        np.add.at(total, index[near], difference[near])
        np.add.at(squares, index[near], difference[near] ** 2)
    return _Sightings(agree, through, np.where(np.isfinite(nearest), nearest, 0), count, total, squares)


def _colours(xyz: np.ndarray, frames: list[DepthFrame], tolerance: float) -> np.ndarray:
    """Median colour of each point over the photos that see it (its depth agrees with the depth map there)."""
    samples: list[list[np.ndarray]] = [[] for _ in range(3)]
    owners = []
    for frame in frames:
        if frame.image is None or not len(xyz):
            continue
        index, u, v, z, measured = _project(frame, xyz)
        ok = (measured > 0) & (np.abs(measured - z) < tolerance)
        visible = index[ok]
        if not len(visible):
            continue
        h, w = frame.image.shape[:2]
        sx, sy = w / frame.frame.width, h / frame.frame.height  # in case the photo is stored at another size
        pixels = frame.image[np.clip((v[ok] * sy).astype(int), 0, h - 1), np.clip((u[ok] * sx).astype(int), 0, w - 1)]
        owners.append(visible)
        for c in range(3):
            samples[c].append(pixels[:, 2 - c])  # BGR → RGB
    rgb = np.full((len(xyz), 3), 160, np.uint8)
    if not owners:
        return rgb
    point = np.concatenate(owners)
    counts = np.bincount(point, minlength=len(xyz))
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    middle = starts + (counts - 1) // 2
    has = counts > 0
    for c in range(3):
        values = np.concatenate(samples[c])
        order = np.lexsort((values, point))
        rgb[has, c] = values[order][middle[has]]
    return rgb


def agreement(frames: list[DepthFrame], lags: tuple[int, ...] = (1, 5, 20), every: int = 2) -> float | None:
    """How well the frames' depth maps agree with each other under their poses: frame i's depth
    points seen from frame i + lag (in time): the share of the latter's depth pixels there within
    max(5 cm, 2% of the depth) of the nearest of them; the median over the pairs, averaged over the lags. Short
    lags measure jitter between neighbouring poses, long ones drift. None if no pair overlaps.

    The depth maps are measured independently of the photos the drift correction works from, so
    this checks whether a correction made the poses better or worse."""
    ordered = sorted(frames, key=lambda f: f.frame.time)
    scores = []
    for lag in lags:
        shares = [s for i in range(0, len(ordered) - lag, every) if (s := _pair_agreement(ordered[i], ordered[i + lag])) is not None]
        if shares:
            scores.append(float(np.median(shares)))
    return float(np.mean(scores)) if scores else None


def _pair_agreement(a: DepthFrame, b: DepthFrame, min_pixels: int = 200) -> float | None:
    origin, dirs, depth = _rays(a, np.inf)
    index, u, v, z, _ = _project(b, origin + dirs * depth[:, None])
    if not len(index):
        return None
    # what b sees in front of it: the nearest of a's points per depth pixel of b
    f = b.frame
    dh, dw = b.depth.shape
    pixel = np.clip((v * dh / f.height).astype(int), 0, dh - 1) * dw + np.clip((u * dw / f.width).astype(int), 0, dw - 1)
    nearest = np.full(dh * dw, np.inf)
    np.minimum.at(nearest, pixel, z)
    mine = b.depth.ravel().astype(np.float64)
    both = np.isfinite(nearest) & (mine > 0)
    if both.sum() < min_pixels:
        return None
    return float(np.mean(np.abs(mine[both] - nearest[both]) <= np.maximum(0.05, 0.02 * mine[both])))
