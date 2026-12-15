"""Turn what is known about a scan so far into coverage, hints and a "complete" verdict.

Pure functions on cheap signals, so they are easy to test and to tune. The thresholds are first
guesses: TODO tune them on real scans once the frontend can stream.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .protocol import Hint

DIRECTION_BINS = 12
"""Viewing directions around the vertical axis, 30 degrees each."""


@dataclass(frozen=True)
class CompletenessCriteria:
    min_frames: int = 40
    """More than `SfmOptions.min_frames`: enough frames is necessary, not sufficient."""

    min_registered_fraction: float = 0.8
    """Share of frames in the rough sparse model. Higher than the 0.5 `process_scan` needs, so a
    scan called complete here is very likely to process fine."""

    min_coverage: float = 10 / 12
    """Share of direction bins filmed. A room seen from every direction except one corner is fine."""

    blurry_ratio: float = 0.4
    """A frame is blurry if its sharpness is below this share of the scan's median sharpness."""


def direction_coverage(angles: Sequence[float], bins: int = DIRECTION_BINS) -> list[bool]:
    """Which of `bins` equal sectors around the vertical axis the angles (in degrees) fall into."""
    covered = [False] * bins
    for angle in angles:
        covered[int(angle % 360 // (360 / bins)) % bins] = True
    return covered


def is_blurry(sharpness: float, scan_sharpness: Sequence[float], criteria: CompletenessCriteria = CompletenessCriteria()) -> bool:
    """Relative to the scan itself: absolute sharpness depends too much on scene and camera."""
    if len(scan_sharpness) < 5:
        return False
    return sharpness < criteria.blurry_ratio * float(np.median(scan_sharpness))


def is_complete(frames: int, registered_fraction: float | None, coverage: Sequence[bool],
                criteria: CompletenessCriteria = CompletenessCriteria()) -> bool:
    """`registered_fraction` is the share of frames in the last rough model, None if there is none yet."""
    if frames < criteria.min_frames or registered_fraction is None:
        return False
    return registered_fraction >= criteria.min_registered_fraction and np.mean(coverage) >= criteria.min_coverage


def hints(frames: int, registered_fraction: float | None, coverage: Sequence[bool], *, blurry: bool, tracking_lost: bool,
          criteria: CompletenessCriteria = CompletenessCriteria()) -> list[Hint]:
    """What the user should do now, most urgent first."""
    out = []
    if tracking_lost:
        out.append(Hint(code="tracking_lost", message="Lost track. Go back to what you filmed last and continue slowly."))
    if blurry:
        out.append(Hint(code="blurry", message="Too blurry. Move more slowly or turn on more light."))
    if registered_fraction is not None and registered_fraction < criteria.min_registered_fraction:
        out.append(Hint(code="partial_coverage", message="Parts of the scan could not be placed in 3D. Film them again, slowly."))
    if np.mean(coverage) < criteria.min_coverage:
        out.append(Hint(code="uncovered_directions", message="Some directions are not filmed yet. Turn to fill the gaps."))
    if frames < criteria.min_frames:
        out.append(Hint(code="keep_going", message="Keep going: walk along every wall."))
    return out
