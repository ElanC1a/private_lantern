"""Types shared between the backend modules.

This file is the contract between the three backend areas (API, reconstruction, change detection).
TODO: agree the real shape
"""

from typing import Literal

from pydantic import BaseModel

Point = tuple[float, float, float]


class RoomModel(BaseModel):
    """3D model of one recording"""

    points: list[Point] = []
    point_errors: list[float] | None = None
    """Per point, in the order of `points`: the estimated standard error of its position, in
    metres. AR scans only (None for the others, whose units are not metres)."""
    point_tiers: list[int] | None = None
    """Per point, in the order of `points`: how it was measured. 0 core (the phone's depth agrees
    across frames, or a triangulated SIFT point), 1 gap and 2 last resort (depth that disagrees more,
    kept only where the model would have a hole, see reconstruction/xr/depth.py). AR scans only."""


class ScanError(BaseModel):
    """Why a scan or one of its frames could not be used.

    `code` is stable and meant for the frontend to branch on. `message` says what went wrong and
    `hint` what the user can do about it; both are written for the person scanning.
    """

    code: str
    message: str
    hint: str


class ReconstructionResult(BaseModel):
    """What reconstruction reports for one scan.

    Only the final statuses: `collecting` and `processing` are set by the API itself.
    `incomplete` means more frames can fix it (upload more, then process again), `failed` means
    the scan has to be redone. `error` is set exactly when the status is not `ok`.
    """

    status: Literal["ok", "incomplete", "failed"]
    error: ScanError | None = None
    num_frames: int = 0
    num_registered: int = 0
    """Frames placed in 3D and used for the model: those COLMAP could place; for an AR scan every
    tracked frame the model was built from, depth-only frames included (XrModelInfo.num_frames)."""
    num_points: int = 0


class PreviewInfo(BaseModel):
    """The newest preview of a scan's model, written while it is being built (see reconstruction/preview.py).

    `version` goes up with every preview, so a client only downloads a preview it has not seen.
    Previews of one processing run share one coordinate frame (+y up), so a viewer can swap them
    without the model jumping. That frame is close to, but not the same as, the final model's.
    """

    version: int
    source: Literal["live", "cameras", "refined", "points", "final"]
    """What produced it: the live service's rough model, or a step of the mapper (cameras placed,
    bundle adjustment, points added), or the finished model."""
    calibration_pass: int = 0
    """Mapping pass (see reconstruction/sfm.py); 0 for the live and the final preview."""
    num_frames: int = 0
    """Frames placed in this preview."""
    num_points: int = 0


class ProcessingProgress(BaseModel):
    """Where reconstruction is while a scan is `processing`."""

    stage: Literal["video", "features", "matching", "mapping", "finishing"]
    message: str
    """What is happening, for the person waiting."""
    done: int = 0
    total: int = 0
    """Progress within the stage, when it is known (frames for `features`), else 0 and 0."""
    preview: PreviewInfo | None = None


class Change(BaseModel):
    kind: Literal["moved", "missing", "new"]
    position: Point
    previous_position: Point | None = None
    label: str | None = None
    """What to call it: the twin's class where the twin named the object there, else its size
    ("Small item", "Chair-sized object", "Large object"; changes/names.py). None: "Object"."""
    uncertain: bool = False
    """Made mostly of gap fill (points an AR scan guessed where its depth saw too little): it may
    be a real change or the guess (changes/candidates.py `find_clusters`)."""
