"""Names for changes (`describe` in __init__.py): what the Changes list calls them instead of "Object".

The comparison sees points, not objects, so a change is named by its size: the largest extent of
its points (2nd to 98th percentile on each axis, so a stray point does not count), in metres for AR
pairs, else estimated from the scan's height (candidates.metres). A move is
named by the larger of its two ends: one of them may be a fragment.

Where the twin (backend/twin) has already built a scan's scene and named an object there (a
detector's class, not "object"), that name is used instead: the worker passes the scenes' named
objects (`NamedObject`) when they exist; it does not build them, which takes minutes.
"""

from dataclasses import dataclass

import numpy as np

SMALL_ITEM = 0.35
"""Metres: up to this, a "Small item" (a bottle, a bag, a box of paper)."""
LARGE_OBJECT = 1.2
"""Metres: beyond this, a "Large object" (a table, a shelf, a sofa); in between "Chair-sized object"."""
TWIN_MARGIN = 0.15
"""Metres around a twin object's box within which a change's position counts as that object."""


def size_name(points: np.ndarray, metre: float) -> str:
    """The size class of a cluster of points; `metre`: one metre in their units."""
    extent = np.percentile(points, 98, axis=0) - np.percentile(points, 2, axis=0)
    size = float(extent.max()) / metre
    if size <= SMALL_ITEM:
        return "Small item"
    if size <= LARGE_OBJECT:
        return "Chair-sized object"
    return "Large object"


@dataclass(frozen=True)
class NamedObject:
    """An object the twin named in one scan: its class, and its box (centre, width/height/depth
    along its own axes) in that scan's coordinates."""

    label: str
    centre: tuple[float, float, float]
    size: tuple[float, float, float]

    def placed(self, transform) -> "NamedObject":
        """The same object in another frame (an Alignment: after scan to before scan)."""
        centre = transform.apply(np.asarray([self.centre], float))[0]
        return NamedObject(self.label, tuple(map(float, centre)), tuple(float(s) * transform.scale for s in self.size))

    def distance(self, position, metre: float) -> float | None:
        """How far `position` is from the box's centre on the floor plan, if it lies within the box
        (as a cylinder around its centre, so the box's yaw does not matter) and TWIN_MARGIN; else None."""
        offset = np.subtract(position, self.centre)
        horizontal = float(np.hypot(offset[0], offset[2]))
        margin = TWIN_MARGIN * metre
        if horizontal > np.hypot(self.size[0], self.size[2]) / 2 + margin or abs(offset[1]) > self.size[1] / 2 + margin:
            return None
        return horizontal


def twin_label(position, objects: list[NamedObject], metre: float) -> str | None:
    """The label of the named object around `position`, the nearest if there are several."""
    found = [(d, o.label) for o in objects if (d := o.distance(position, metre)) is not None]
    return min(found)[1].capitalize() if found else None
