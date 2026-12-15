"""Drop the frames that the rest of the model does not hold in place.

COLMAP's global mapper places every frame it can link at all. A stretch of frames that shares few
points with the rest (a plain wall, a quick turn) is then placed only through the directions
between frames, and can land outside the room at the wrong scale, with points of its own far away.
On a recorded corridor (Dec 2026) 15 frames landed 10x farther from the path than the rest; their
points made up 15% of the cloud and inflated its size 4x, so no comparison with another scan of
the same corridor could align. The same stretch of the same video, mapped again, landed in place.

The check, after mapping:

1. **Main part**: start from the frame that sees the most points and add every frame that sees at
   least `min_shared_points` of the points the part already holds (COLMAP's own rule for adding a
   frame to a model, at a lower bar), until none is left to add. A point counts only for the
   frames that see it at about the distance they see their other points at (within
   `max_depth_ratio` of their median): a stretch placed at the wrong scale is still tied to the
   rest by the points it shares, but sees them at a distance that does not fit its own points.
2. **Loosely held frames** (the rest) are kept only if their camera is inside the room the main
   part's points span (a phone films a room from inside it) and they see their points at the
   room's scale (their median distance within `max_depth_ratio` of the main part's frames'). The
   others are dropped, with every point that loses its last views.

The frames that are dropped then count as not placed, so a model that loses too many is
`incomplete` (`partial_coverage`) like any other.

Why the scale rules: on a Live scan of a large hall (Dec 2026, 72 frames), one run of the global
mapper shrank frames 28-71 with their points about 30,000x, to a spot next to the opening stretch
(frames 0-7), which stayed at full size. Frame 28 tied the two together: it saw 10 points of the
opening stretch (exactly `min_shared_points`) about 35 units away and its other 100 points about
1 mm away. So both made one main part, the room box spanned the full-size stretch, and the model
came out `ok` with a camera path 4,700x the room's size. The shrunken part itself had the right
shape (its camera path matched the deployed model's within 7% of its size). With the rules, the
shrunken part is the room and the full-size stretch, now outside it, is dropped. The mapper does
this by chance and in all sizes: of 12 more runs on the same scan (fresh, or from the live model's
lens), one left 4 frames with their points 5,000x shrunk inside the room (now dropped by rule 2),
two left 3-4 frames 30-100x off (kept: within the bound). On the 34 other stored models (Live,
upload and AR scans) the rules drop the same frames as before: there no frame saw a point more
than 50x nearer or farther than its median except 45 views in one (2 beyond 100x), and no frame's
median distance was more than 70x from the model's (0.45-2.2x on the synthetic rooms and most AR
scans, up to 70x on poor Live scans).
"""

import logging
from dataclasses import dataclass

import numpy as np
import pycolmap

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConsistencyOptions:
    min_shared_points: int = 10
    """A frame joins the main part if it sees at least this many of the part's points."""
    room_quantile: float = 0.02
    """The room is the box between these quantiles of the main part's points (per axis)..."""
    room_margin: float = 0.25
    """...grown by this share of its size on every side."""
    max_depth_ratio: float = 100.0
    """A point holds a frame in place only if the frame sees it at no more than this factor nearer
    or farther than the median distance of the frame's points, and a loosely held frame stays only
    if that median is within this factor of the main part's frames'. A phone in a room sees its
    points from about 0.3 to 30 m; see above for what good models show."""


def drop_detached(reconstruction: pycolmap.Reconstruction, options: ConsistencyOptions = ConsistencyOptions()) -> list[str]:
    """Deregister the frames described above, in place, with every point that loses its last
    views. Returns their names."""
    images = {image_id: image for image_id, image in reconstruction.images.items() if image.has_pose}
    sees = {image_id: {p.point3D_id for p in image.points2D if p.has_point3D()} for image_id, image in images.items()}
    centres = {image_id: image.projection_center() for image_id, image in images.items()}
    points = {point_id: point.xyz for point_id, point in reconstruction.points3D.items()}
    dropped = sorted(detached(sees, centres, points, options), key=lambda i: images[i].name)
    for image_id in dropped:
        for index, point in enumerate(images[image_id].points2D):
            if point.has_point3D():
                reconstruction.delete_observation(image_id, index)  # deletes the point at its last two views
        reconstruction.deregister_frame(images[image_id].frame_id)
    names = [images[i].name for i in dropped]
    if names:
        log.warning("dropped %d frame(s) placed outside the room the rest of the model spans: %s", len(names), ", ".join(names))
    return names


def detached(sees: dict[int, set[int]], centres: dict[int, np.ndarray], points: dict[int, np.ndarray],
             options: ConsistencyOptions = ConsistencyOptions()) -> set[int]:
    """The frames to drop: `sees` maps a frame to the ids of the points it sees, `centres` a frame
    to its camera centre, `points` a point id to its position."""
    if not sees:
        return set()
    scale = {i: _median_distance(ids, centres[i], points) for i, ids in sees.items()}
    sees = {i: {p for p in ids if _fits(np.linalg.norm(points[p] - centres[i]), scale[i], options.max_depth_ratio)}
            for i, ids in sees.items()}
    main = _main_part(sees, options.min_shared_points)
    held = set().union(*(sees[i] for i in main))
    if not held:
        return set()
    xyz = np.array([points[p] for p in held])
    low, high = np.quantile(xyz, [options.room_quantile, 1 - options.room_quantile], axis=0)
    margin = options.room_margin * (high - low)
    low, high = low - margin, high + margin
    room_scale = np.median([scale[i] for i in main if scale[i] is not None])

    def in_place(i: int) -> bool:
        inside = np.all(centres[i] >= low) and np.all(centres[i] <= high)
        return bool(inside) and (scale[i] is None or _fits(scale[i], room_scale, options.max_depth_ratio))

    return {i for i in sees.keys() - main if not in_place(i)}


def _median_distance(ids: set[int], centre: np.ndarray, points: dict[int, np.ndarray]) -> float | None:
    """How far a camera at `centre` sees the points `ids`: the median distance (None without points)."""
    if not ids:
        return None
    return float(np.median(np.linalg.norm(np.array([points[p] for p in ids]) - centre, axis=1)))


def _fits(distance: float, typical: float, max_ratio: float) -> bool:
    return typical / max_ratio <= distance <= typical * max_ratio


def _main_part(sees: dict[int, set[int]], min_shared: int) -> set[int]:
    """The largest group of frames held together by shared points. Each group is grown from the
    frame that sees the most points among those not in a group yet."""
    left, parts = set(sees), []
    while left:
        seed = max(left, key=lambda i: len(sees[i]))
        part, held = {seed}, set(sees[seed])
        grown = True
        while grown:
            grown = False
            for image_id in list(left - part):
                if len(sees[image_id] & held) >= min_shared:
                    part.add(image_id)
                    held |= sees[image_id]
                    grown = True
        parts.append(part)
        left -= part
    return max(parts, key=len)
