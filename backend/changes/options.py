"""Comparison options, and each point's estimated error and tier from the reconstruction.

AR reconstructions can say how far each point may be off (`RoomModel.point_errors`, a standard
error in metres) and how it was made (`RoomModel.point_tiers`: 0 core, 1 gap fill, 2 last resort;
gap tiers only where the core model is empty). Classic scans and older models have neither: they
count as all core, and their error is the pair-level estimate in candidates.py.

The comparison always uses them (alignment fits and scores only core points; a point counts as
unmatched only beyond ERROR_SIGMAS combined standard errors), and a cluster made mostly of gap fill
is reported as uncertain (changes/README.md, "How it works"). These were switches until 9 Dec 2026
(`CHANGES_POINT_ERRORS`, `CHANGES_UNCERTAIN_GAP_FILL`, with `CHANGES_METRIC_ALIGNMENT`,
`CHANGES_METRIC_CELLS`, `CHANGES_PARTIAL_MOVES` and `CHANGES_SIZE_NAMES`); their behaviour, on by
default, is now the only one. `CompareOptions.floor_plane` is the one switch left.
"""

from dataclasses import dataclass

import numpy as np

from models import RoomModel

ERROR_SIGMAS = 3.0
"""Two points match when they are within this many combined standard errors of each other."""

GAP_ERROR_SCALE = 2.0
"""Gap fill (tier > 0) is taken to be this many times as far off as its `point_errors` say. In
simulated rooms the reconstruction's stated errors understate the real ones by 1.3-2.5x for gap
tiers (tier 1 says ~7.5 cm and is 9-15 cm off, tier 2 says 17-20 cm and is 27-44 cm off; MR !102).
Since gap-fill clusters are reported (as uncertain) instead of dropped, an understated error would
turn its scatter into reports."""


@dataclass(frozen=True)
class CompareOptions:
    floor_plane: bool = True
    """C1, CHANGES_FLOOR_PLANE (server env, api/config.py). Unmatched points within a cell (at
    most 10 cm) of the floor under them, or below it, are left out before clustering (planes.py):
    two reconstructions of one floor disagree by a few centimetres in patches, a glossy floor
    mirrors the room below it, and the floor that a new object now hides comes out as a flat
    "missing" patch beside it; none of that is an object, and an object standing on the floor is no
    longer merged with such patches. Off gives this part as before it: more changes found, but also
    more false alarms; it stays a switch until Robin decides."""


@dataclass(frozen=True)
class PointInfo:
    """A model's distinct points (np.unique order) with their error (NaN: unknown) and tier."""

    points: np.ndarray
    errors: np.ndarray
    tiers: np.ndarray

    @property
    def gap(self) -> np.ndarray:
        return self.tiers > 0


def _field(model: RoomModel, name: str, count: int, dtype) -> np.ndarray | None:
    """A per-point field of the model if it has one that fits its points, else None."""
    values = getattr(model, name, None)
    if values is None:
        return None
    values = np.asarray(values, dtype=dtype)
    return values if values.shape == (count,) else None


def point_info(model: RoomModel) -> PointInfo:
    """The model's distinct points as candidates.py uses them, with their errors and tiers kept
    in the same order (np.unique sorts the points)."""
    points = np.asarray(model.points, dtype=float).reshape(-1, 3)
    errors = _field(model, "point_errors", len(points), float)
    tiers = _field(model, "point_tiers", len(points), int)
    if errors is None:
        errors = np.full(len(points), np.nan)
    errors = np.where(np.isfinite(errors) & (errors >= 0), errors, np.nan)
    if tiers is None:
        tiers = np.zeros(len(points), int)
    unique, first = np.unique(points, axis=0, return_index=True)
    return PointInfo(unique, errors[first], tiers[first])


def core_points(model: RoomModel) -> RoomModel:
    """Only the model's core points (tier 0), if it marks tiers and enough of them are core."""
    tiers = _field(model, "point_tiers", len(model.points), int)
    if tiers is None or not tiers.any() or np.count_nonzero(tiers == 0) < 30:
        return model
    return RoomModel(points=[point for point, tier in zip(model.points, tiers) if tier == 0])
