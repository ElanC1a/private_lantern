"""Depth fusion (reconstruction/xr/depth.py): the core rule, and the gap and last-resort tiers that
fill the holes it leaves.

Run from `backend/`:  python -m pytest reconstruction/tests/test_xr_depth.py -v   (about a minute)
"""

from dataclasses import replace

import numpy as np
import pytest
from scipy.spatial import cKDTree

from reconstruction.demo_rooms import _nearest
from reconstruction.xr.capture import XrFrame
from reconstruction.xr.depth import CORE, GAP, LAST, DepthFrame, DepthOptions, _BlockGrid, _cap, _rays, _sightings, _surface, _zero_crossings, fuse_depth
from reconstruction.xr.simulate import DepthError, sensor_depth

from .synthetic_room import FURNITURE, ROOM, camera_path

W, H, FOCAL = 160, 120, 120.0
HALL = [(np.array([-6.0, 0.0, -5.0]), np.array([6.0, 3.0, 5.0]))]
"""A hall around the walk: its walls are 4-6 m away, where one frame's depth is off by 10-25 cm
(`DepthError`) and the core rule keeps only part of them."""
STRIP = (np.array([-6.1, -5.9]), np.array([0.8, 1.6]), np.array([-1.0, 0.0]))
"""x, y, z range of a strip of the hall's left wall (x = -6), which frames 10-17 see."""


def _pixel_rays(w, h, f):
    u, v = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    return np.stack([(u - w / 2) / f, (v - h / 2) / f, np.ones_like(u)], axis=-1).reshape(-1, 3)


def _frames(boxes, num=36, strip_seen_by=(), ghost=False) -> list[DepthFrame]:
    """Phone depth (`DepthError`, without holes and outliers) of a walk around `boxes`, exact poses.
    With `strip_seen_by`, only those frames measure `STRIP`; with `ghost`, frame 0 has a wrong
    patch of depth in front of it."""
    centres, rotations = camera_path(num)
    frames = []
    for i in range(num):
        dirs = _pixel_rays(W, H, FOCAL) @ rotations[i].T
        distance = _nearest(np.broadcast_to(centres[i], dirs.shape), dirs, boxes)  # along the ray (z = 1)
        depth = sensor_depth(distance.reshape(H, W).astype(np.float32), DepthError(width=W, outliers=0, holes=0), seed=i).ravel()
        if strip_seen_by and i not in strip_seen_by:
            depth[_in(centres[i] + dirs * distance[:, None], STRIP)] = 0
        if ghost and i == 0:
            depth.reshape(H, W)[50:70, 70:90] = 0.8  # a surface in the free space in front of the camera
        pose = np.c_[rotations[i], centres[i]]
        frame = XrFrame(name=f"frame_{i:05d}.jpg", world_from_camera=pose, focal=(FOCAL, FOCAL), principal_point=(W / 2, H / 2),
                        width=W, height=H, time=float(i))
        frames.append(DepthFrame(frame, pose, depth.reshape(H, W).astype(np.float32)))
    return frames


def _in(xyz, box):
    return np.all([(xyz[:, a] >= box[a][0]) & (xyz[:, a] <= box[a][1]) for a in range(len(box))], axis=0)


def _to_walls(xyz):
    lo, hi = HALL[0]
    return np.abs(np.minimum(xyz - lo, hi - xyz)).min(axis=1)


def _main_rule(frames: list[DepthFrame], options: DepthOptions) -> np.ndarray:
    """The points the rule before the tiers keeps (main up to 8 Dec 2026), from the same steps."""
    import reconstruction.xr.depth as depth

    captured = {}
    real = depth._zero_crossings

    def spy(grid, value, valid, cells, lo, voxel):
        captured["args"] = (grid, value, valid, cells, lo, voxel)
        return real(grid, value, valid, cells, lo, voxel)

    depth._zero_crossings = spy
    try:
        fuse_depth(frames, replace(options, tiers=False))
    finally:
        depth._zero_crossings = real
    grid, value, valid, (error, _), lo, voxel = captured["args"]
    xyz, _, (error,) = _zero_crossings(grid, value, valid, (error,), lo, voxel)
    seen = _sightings(xyz, frames, options.truncation)
    keep = (seen.through <= seen.agree) & (error <= np.maximum(options.precision, options.relative_precision * seen.distance))
    return xyz[keep]


@pytest.fixture(scope="module")
def hall():
    frames = _frames(HALL)
    return frames, fuse_depth(frames, replace(DepthOptions(), tiers=False)), fuse_depth(frames, DepthOptions())


def test_without_tiers_the_points_are_those_of_the_core_rule(hall):
    frames, off, on = hall
    np.testing.assert_array_equal(off.xyz, _main_rule(frames, DepthOptions()))
    assert (off.tiers == CORE).all() and len(off.errors) == len(off.xyz)
    core = on.tiers == CORE
    np.testing.assert_array_equal(on.xyz[core], off.xyz)  # the tiers only add points, after the core ones
    np.testing.assert_array_equal(on.errors[core], off.errors)
    assert (np.diff(on.tiers.astype(int)) >= 0).all()


def test_gap_tier_fills_far_walls_the_core_rule_leaves_holes_in(hall):
    _, off, on = hall
    options = DepthOptions()
    gap = on.tiers == GAP
    assert gap.sum() > 0.3 * len(off.xyz)
    assert (on.errors[gap] <= options.gap_precision).all()
    # only where no core point is near: the gap tier fills holes, it does not thicken surfaces
    assert (cKDTree(off.xyz).query(on.xyz[gap])[0] >= options.gap_radius).all()
    # on the walls, about as far off as it says (and further off than the core points)
    error = _to_walls(on.xyz[gap])
    assert np.median(error) < 1.5 * np.median(on.errors[gap])
    assert np.median(_to_walls(off.xyz)) < np.median(error) < options.gap_precision


def test_last_resort_tier_fills_what_too_few_frames_saw():
    options = DepthOptions()
    seen_by = tuple(range(16 - options.last_views, 16))  # of the frames that face the strip
    frames = _frames(HALL, strip_seen_by=seen_by)
    strip = (STRIP[0] + [-0.2, 0.2], STRIP[1] + [0.2, -0.2], STRIP[2] + [0.2, -0.2])
    assert _in(fuse_depth(frames, replace(options, tiers=False)).xyz, strip).sum() == 0
    on = fuse_depth(frames, options)
    filled = _in(on.xyz, strip)
    assert filled.sum() > 20 and (on.tiers[filled] == LAST).all()
    assert np.median(np.abs(on.xyz[filled, 0] + 6)) < options.last_precision  # on the wall, about
    last = on.tiers == LAST
    assert (on.errors[last] <= options.last_precision).all()
    assert (on.errors[last] >= options.noise[0] / options.last_views).all()  # at least the phone's noise
    assert (cKDTree(on.xyz[on.tiers < LAST]).query(on.xyz[last])[0] >= options.last_radius).all()
    fewer = replace(options, last_views=options.last_views + 1)
    assert _in(fuse_depth(frames, fewer).xyz, strip).sum() == 0


def test_see_through_rule_holds_in_every_tier():
    frames = _frames([ROOM, *FURNITURE], ghost=True)
    on = fuse_depth(frames, DepthOptions())
    # frame 0 put a surface 0.8 m in front of itself; the other frames see the room through it
    rotation, centre = frames[0].world_from_camera[:, :3], frames[0].world_from_camera[:, 3]
    local = (on.xyz - centre) @ rotation
    u = FOCAL * local[:, 0] / local[:, 2] + W / 2
    v = FOCAL * local[:, 1] / local[:, 2] + H / 2
    ghost = (np.abs(local[:, 2] - 0.8) < 0.15) & (u > 72) & (u < 88) & (v > 52) & (v < 68)
    assert ghost.sum() == 0


def test_points_come_core_first_and_the_cap_keeps_the_core():
    tier = np.array([2, 0, 1, -1, 0, 1, 2, 0], np.int8)
    np.testing.assert_array_equal(_cap(tier, 10), [1, 4, 7, 2, 5, 0, 6])
    kept = _cap(tier, 4)
    assert sorted(kept[:3].tolist()) == [1, 4, 7] and tier[kept[3]] == 1
    kept = _cap(tier, 2)
    assert len(kept) == 2 and (tier[kept] == 0).all()


# --- the sparse grid ------------------------------------------------------------------------------


def _dense_surface(rays, options: DepthOptions):
    """`_surface` as it was until 8 Dec 2026: the same votes into a dense grid over the whole box."""
    surface = np.concatenate([origin + dirs * depth[:, None] for origin, dirs, depth in rays if len(depth)])
    lo = np.percentile(surface, 0.5, axis=0) - 2 * options.truncation
    hi = np.percentile(surface, 99.5, axis=0) + 2 * options.truncation
    shape = np.ceil((hi - lo) / options.voxel).astype(int) + 1
    tsdf = np.zeros(int(np.prod(shape)), np.float32)
    weight, squares, views = np.zeros_like(tsdf), np.zeros_like(tsdf), np.zeros(tsdf.shape, np.uint16)
    for origin, dirs, depth in rays:
        w = 1.0 / np.maximum(depth, 0.5) ** 2
        seen = []
        for offset in np.arange(-options.truncation, options.truncation + 1e-9, options.voxel / 2):
            cell = np.floor((origin + dirs * (depth + offset)[:, None] - lo) / options.voxel).astype(np.int64)
            inside = np.all((cell >= 0) & (cell < shape), axis=1)
            vote = np.clip(-offset / options.truncation, -1, 1)
            unique, inverse = np.unique(np.ravel_multi_index(cell[inside].T, shape), return_inverse=True)
            tsdf[unique] += np.bincount(inverse, weights=w[inside] * vote).astype(np.float32)
            weight[unique] += np.bincount(inverse, weights=w[inside]).astype(np.float32)
            squares[unique] += np.bincount(inverse, weights=w[inside] * vote**2).astype(np.float32)
            seen.append(unique)
        views[np.unique(np.concatenate(seen))] += 1
    with np.errstate(invalid="ignore", divide="ignore"):
        value = np.where(weight > 0, tsdf / weight, 0).astype(np.float32)
        spread = np.sqrt(np.maximum(np.where(weight > 0, squares / weight, 0) - value**2, 0)) * options.truncation
        error = (spread / np.sqrt(np.maximum(views, 1))).astype(np.float32)
    strong = weight >= options.min_weight
    error[strong] = 0
    valid = strong | (views >= options.min_views)
    cells = ((views >= options.last_views) | valid if options.tiers else valid).reshape(shape)
    value, error, invalid = value.reshape(shape), error.reshape(shape), ~valid.reshape(shape)
    gradient = np.stack(np.gradient(value), axis=-1)
    points, normals, errors, invalids = [], [], [], []
    for axis in range(3):
        a, b = [slice(None)] * 3, [slice(None)] * 3
        a[axis], b[axis] = slice(0, -1), slice(1, None)
        a, b = tuple(a), tuple(b)
        va, vb = value[a], value[b]
        crossing = cells[a] & cells[b] & (np.sign(va) != np.sign(vb)) & (np.abs(va - vb) > 0.2) & (np.abs(va - vb) < 1.9)
        position = lo + (np.argwhere(crossing) + 0.5) * options.voxel
        position[:, axis] += va[crossing] / (va[crossing] - vb[crossing]) * options.voxel
        g = gradient[a][crossing] + gradient[b][crossing]
        points.append(position)
        normals.append(g / (np.linalg.norm(g, axis=1, keepdims=True) + 1e-9))
        errors.append(np.maximum(error[a][crossing], error[b][crossing]))
        invalids.append(invalid[a][crossing] | invalid[b][crossing])
    return np.concatenate(points), np.concatenate(normals), np.concatenate(errors), np.concatenate(invalids), int(np.prod(shape))


@pytest.mark.parametrize("tiers", [False, True])
def test_sparse_grid_gives_the_dense_grids_points(tiers):
    # A small room, so the dense grid fits: the same points, normals, errors and cells, bit for bit,
    # in the same order, from a fraction of the cells.
    frames = _frames([ROOM, *FURNITURE], num=12)
    options = replace(DepthOptions(), tiers=tiers)
    rays = [_rays(f, options.max_depth) for f in frames]
    xyz, normals, error, invalid, grid = _surface(rays, options)
    dense = _dense_surface(rays, options)
    assert len(xyz) > 5000
    for sparse, reference in zip((xyz, normals, error, invalid), dense):
        assert sparse.dtype == reference.dtype and np.array_equal(sparse, reference)
    assert grid.count * 8**3 < 0.5 * dense[-1]


def test_block_grid_finds_cells_across_blocks():
    grid = _BlockGrid(np.array([20, 9, 17]))
    rng = np.random.default_rng(0)
    cells = np.stack([rng.integers(0, n, 300) for n in grid.shape], axis=1)
    index = grid.allocate(cells)
    assert len(np.unique(index)) == len(np.unique(cells, axis=0))  # one storage cell per cell
    assert np.array_equal(grid.index(cells), index) and np.array_equal(grid.cells(index), cells)
    outside = np.array([[-1, 0, 0], [20, 0, 0], [0, 9, 0]])
    assert np.all(grid.index(outside) == -1)
    assert np.array_equal(grid.allocate(cells[:10]), index[:10])  # allocated once
