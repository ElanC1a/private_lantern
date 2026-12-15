"""Experimental verdicts for recorded benchmark clusters, in benchmark metres."""

from dataclasses import dataclass
from itertools import product

import numpy as np

from twin.geometry import PERSIST_TOLERANCE_M


@dataclass(frozen=True)
class VerificationOptions:
    min_angle_deg: float = 12
    min_patch_points: int = 6
    min_patch_fraction: float = 0.15
    min_depth_pixels: int = 3


def _largest_patch(points, cell):
    """Use the same 26-neighbour connectivity as change clustering."""
    cells, counts = np.unique(np.floor(points / cell).astype(int), axis=0, return_counts=True)
    remaining = dict(zip(map(tuple, cells), map(int, counts)))
    offsets = list(product((-1, 0, 1), repeat=3))
    largest = 0
    while remaining:
        seed, count = remaining.popitem()
        stack = [seed]
        while stack:
            x, y, z = stack.pop()
            for dx, dy, dz in offsets:
                neighbour = (x + dx, y + dy, z + dz)
                if neighbour in remaining:
                    count += remaining.pop(neighbour)
                    stack.append(neighbour)
        largest = max(largest, count)
    return largest


def _independent_support(directions, observations, min_angle_deg, n):
    if len(observations) < 2:
        return np.zeros(n, dtype=bool)
    directions = np.asarray(directions)
    support = np.asarray(observations)
    independent = np.triu(directions @ directions.T <= np.cos(np.deg2rad(min_angle_deg)), 1)
    agreed = np.zeros(n, dtype=bool)
    for view in np.flatnonzero(independent.any(axis=1)):
        agreed |= support[view] & support[independent[view]].any(axis=0)
    return agreed


def camera_verdict(points, buffers, cell, options=VerificationOptions()):
    """Look for the same connected patch being free from two separated angles.

    Each buffer contains raw point depths. Require several occupied pixels in a
    small neighbourhood, and abstain at depth edges or competing observations.
    """
    directions, free_views, same_views = [], [], []
    near = np.zeros(len(points), dtype=bool)
    in_frame = near.copy()
    known = near.copy()
    centre = points.mean(axis=0)
    offsets = np.arange(-2, 3)
    for camera, buffer in buffers:
        pixels, depth = camera.project(points)
        inside = camera.inside(pixels, depth, margin=2)
        if inside.mean() < 0.05:
            continue
        in_frame |= inside
        x, y = pixels[inside].astype(int).T
        neighbourhood = buffer[y[:, None, None] + offsets[:, None], x[:, None, None] + offsets]
        valid = np.isfinite(neighbourhood)
        first = neighbourhood.min(axis=(1, 2))
        last = np.where(valid, neighbourhood, -np.inf).max(axis=(1, 2))
        z = depth[inside]
        tolerance = PERSIST_TOLERANCE_M + 0.03 * z
        known[inside] |= valid.any(axis=(1, 2))
        near[inside] |= first < z - tolerance
        coherent = (last <= first + tolerance) & (valid.sum(axis=(1, 2)) >= options.min_depth_pixels)
        free = np.zeros(len(points), dtype=bool)
        same = free.copy()
        free[inside] = coherent & (first > z + tolerance)
        same[inside] = coherent & (first >= z - tolerance) & (last <= z + tolerance)
        direction = camera.centre - centre
        distance = np.linalg.norm(direction)
        if distance and (free.any() or same.any()):
            directions.append(direction / distance)
            free_views.append(free)
            same_views.append(same)

    # A nearer surface in another view is compatible with a true clear ray.
    # Require equally independent evidence before calling observations conflicting.
    free = _independent_support(directions, free_views, options.min_angle_deg, len(points))
    same = _independent_support(directions, same_views, options.min_angle_deg, len(points))
    agreed = free & ~same
    largest = _largest_patch(points[agreed], cell)
    required = max(options.min_patch_points, int(np.ceil(options.min_patch_fraction * len(points))))
    confirmed = largest >= required
    if confirmed:
        reason = "Connected patch seen through from two directions"
    elif agreed.any():
        reason = "Too little connected free-space support"
    elif same.any():
        reason = "Same-depth observations or insufficient independent free-space support"
    elif near.any():
        reason = "Obstructed views or insufficient independent free-space support"
    elif known.any():
        reason = "Insufficient independent free-space support"
    elif in_frame.any():
        reason = "No usable depth"
    else:
        reason = "Outside camera coverage"
    return {"status": "confirmed" if confirmed else "uncertain", "reason": reason,
            "supported_points": int(agreed.sum()), "point_count": len(points), "largest_patch": largest,
            "required_points": required, "independent_view_pair": bool(agreed.any()),
            "conflicting_points": int((free & same).sum())}


def _local_surface(point, neighbours, radius, tolerance):
    """Estimate height and slope with nearby samples that surround one query."""
    offset = neighbours - point
    horizontal = offset[:, [0, 2]]
    distance = np.linalg.norm(horizontal, axis=1)
    local = (distance <= radius) & (np.abs(offset[:, 1]) <= tolerance + 0.25 * distance)
    heights = offset[local, 1]
    if len(heights) < 6:
        return None
    horizontal = horizontal[local]
    design = np.column_stack((horizontal, np.ones(len(heights))))
    fit = np.linalg.lstsq(design, heights, rcond=None)[0]
    inliers = np.abs(heights - design @ fit) <= tolerance
    if inliers.sum() < max(6, 0.75 * len(heights)):
        return None
    fit = np.linalg.lstsq(design[inliers], heights[inliers], rcond=None)[0]
    # Require support around the point. One-sided samples could be on the
    # preceding tread or across an edge. Angles spanning a semicircle fail.
    x, z = horizontal[inliers].T
    away = np.hypot(x, z) > tolerance
    angles = np.sort(np.arctan2(z[away], x[away]))
    if len(angles) < 3 or np.diff(angles, append=angles[0] + 2 * np.pi).max() >= np.pi:
        return None
    if np.linalg.norm(fit[:2]) > 0.25 or abs(fit[2]) > tolerance:
        return None
    return fit


def floor_verdict(points, clouds, cell):
    """Only explain away a whole cluster if both scans support every point locally."""
    # Both lengths scale with the room, since the classic scan has arbitrary scale.
    radius, tolerance = 3 * cell, 0.30 * cell
    # Preserve separate treads and thin objects by allowing a small height error
    # and restricting each fit to a neighbourhood near the candidate point.
    local_clouds = [
        cloud[np.all((cloud >= points.min(axis=0) - radius) & (cloud <= points.max(axis=0) + radius), axis=1)]
        for cloud in clouds
    ]
    hits = 0
    for point in points:
        first, second = (_local_surface(point, cloud, radius, tolerance) for cloud in local_clouds)
        hits += (first is not None and second is not None and abs(first[2] - second[2]) <= tolerance
                 and np.linalg.norm(first[:2] - second[:2]) <= tolerance / radius)
    return {"status": "same local surface" if hits == len(points) else "unresolved",
            "supported_points": int(hits), "point_count": len(points)}
