"""The twin's data contracts: a scene per scan, and a comparison between two scenes.

Versioned (`schema`), JSON, served as they are to the frontend. Positions are in the scan's model
coordinates (+y up); `units` says what one unit is. A per-scan object id (`o12`) is only valid in
that scene; the identity of an object across scans is its `persistent_id`, handed on by
comparisons (an object matched to an earlier one keeps that one's id).

Kept apart throughout:
- observed: points the reconstruction has (`num_points`, `observed_bounds`),
- predicted: what a model says (`label`, `label_scores`),
- estimated: geometry derived from them (`centre`, `yaw`, `size`),
- confirmed vs uncertain changes (`ChangeStatus`, `confidence`, `evidence`).
"""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

SCENE_SCHEMA = "lantern.twin.scene/1"
COMPARISON_SCHEMA = "lantern.twin.comparison/1"

Vec3 = tuple[float, float, float]


class Units(BaseModel):
    kind: Literal["metres", "estimated-metres", "model"]
    """metres: AR scan (WebXR). estimated-metres: classic scan scaled by the camera's height above
    the floor (a phone is held at about 1.45 m). model: no estimate."""
    to_metres: float = 1.0
    """Multiply a length in model units by this to get metres."""
    uncertainty: float = 0.0
    """Relative uncertainty of `to_metres` (0.15 = ±15%)."""


class Observation(BaseModel):
    """One photo's evidence for an object."""

    frame: str
    label: str | None
    score: float
    points: int
    """Object points this photo saw (visible, inside the mask)."""


class SceneObject(BaseModel):
    id: str
    """Per-scan id, e.g. "o3"."""
    persistent_id: str | None = None
    """Identity across scans of the room; set by comparisons."""
    category: Literal["object", "structure"] = "object"
    label: str
    """Most likely class ("chair"), "object" when no detector named it, or the structure part."""
    label_scores: dict[str, float] = {}
    """Fused class probabilities (top few)."""
    confidence: float
    """That this is a real, single object (geometry and detections together), 0–1."""
    centre: Vec3
    yaw: float
    """Rotation about +y of the object's main horizontal axis (radians); with `size` an oriented box."""
    size: Vec3
    """Extent along its own axes: width (along yaw), height, depth."""
    observed_bounds: tuple[Vec3, Vec3]
    """Axis-aligned box of the points actually observed (no completion)."""
    num_points: int
    point_ids: str
    """Where the object's points are: key into the scene's points file (points.npz)."""
    colour: Vec3
    """Median colour (sRGB 0–1) of its points."""
    colour_histogram: list[float] = []
    """Hue/saturation histogram of its points, for matching."""
    observations: list[Observation] = []
    views: int = 0
    """Photos in which at least part of it was visible."""


class Plane(BaseModel):
    """A structural surface: n · p = d, with n a unit normal."""

    kind: Literal["floor", "ceiling", "wall"]
    normal: Vec3
    offset: float
    num_points: int
    extent: tuple[Vec3, Vec3]


class Structure(BaseModel):
    floor: float
    ceiling: float | None
    planes: list[Plane] = []


class Coverage(BaseModel):
    """Which part of the floor plan the scan saw (for telling "removed" from "not looked at")."""

    origin: tuple[float, float]
    cell: float
    shape: tuple[int, int]
    seen: str
    """Run-length encoded bool grid (x, z), see pipeline.encode_mask."""


class StageInfo(BaseModel):
    name: str
    seconds: float
    peak_rss_mb: float | None = None
    detail: dict = {}


class Scene(BaseModel):
    schema_: str = Field(SCENE_SCHEMA, alias="schema")
    scan_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    pipeline: Literal["classic", "webxr"]
    units: Units
    perception: str
    """Provider that named the objects ("none", "rfdetr-seg-nano", ...)."""
    structure: Structure
    objects: list[SceneObject]
    coverage: Coverage | None = None
    stages: list[StageInfo] = []
    notes: list[str] = []
    input_fingerprint: str = ""
    builder: str = ""
    """Version of the code that built it: a scene from older code is rebuilt (pipeline.scene_is_current)."""

    model_config = {"populate_by_name": True}


class ChangeStatus(StrEnum):
    UNCHANGED = "unchanged"
    MOVED = "moved"
    ROTATED = "rotated"
    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"
    UNCERTAIN = "uncertain"
    NOT_OBSERVED = "not_observed"
    POSSIBLY_OCCLUDED = "possibly_occluded"


class Registration(BaseModel):
    """after → before: p_before = scale · R · p_after + t (`matrix` holds scale · R | t)."""

    status: Literal["ok", "weak", "failed"]
    method: str
    matrix: list[list[float]]
    scale: float
    yaw_degrees: float
    fitness: float
    """Share of the after scan's structure points within tolerance of the before scan's."""
    inlier_rmse: float
    """In before units."""
    confidence: float
    detail: dict = {}


class ObjectChange(BaseModel):
    status: ChangeStatus
    label: str
    persistent_id: str
    before: str | None
    """Object id in the before scene."""
    after: str | None
    """Object id in the after scene."""
    before_centre: Vec3 | None = None
    after_centre: Vec3 | None = None
    """In before coordinates (the after object moved there by the registration)."""
    before_yaw: float | None = None
    after_yaw: float | None = None
    size: Vec3 | None = None
    translation: Vec3 | None = None
    distance: float | None = None
    """In before units; `distance_m` in metres when the units allow."""
    distance_m: float | None = None
    rotation_degrees: float | None = None
    size_change: float | None = None
    """Relative change of the box volume, after vs before."""
    confidence: float
    evidence: dict = {}


class Comparison(BaseModel):
    schema_: str = Field(COMPARISON_SCHEMA, alias="schema")
    id: str
    before: str
    after: str
    status: Literal["processing", "ok", "failed"]
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    units: Units | None = None
    registration: Registration | None = None
    changes: list[ObjectChange] = []
    error: dict | None = None
    stages: list[StageInfo] = []

    model_config = {"populate_by_name": True}
