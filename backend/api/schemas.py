"""The shapes the HTTP API answers with. Shared types (Change, ScanError) come from models.py."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from models import Change, Point, PreviewInfo, ProcessingProgress, ScanError

ScanStatus = Literal["collecting", "processing", "ok", "incomplete", "failed"]
ComparisonStatus = Literal["processing", "ok", "failed"]


def http_error(status_code: int, code: str, message: str, hint: str) -> HTTPException:
    """Every error answer has the same body: `{"detail": {"code", "message", "hint"}}`."""
    return HTTPException(status_code, detail=ScanError(code=code, message=message, hint=hint).model_dump())


class ScanResponse(BaseModel):
    id: str
    status: ScanStatus
    num_frames: int = 0
    """Frames stored so far."""
    num_registered: int = 0
    num_points: int = 0
    error: ScanError | None = None
    """Set when the status is `incomplete` or `failed`."""
    progress: ProcessingProgress | None = None
    """While `processing`: the current step, and the newest preview."""
    preview: PreviewInfo | None = None
    """The newest preview of the model (`GET /api/scans/{id}/preview`), from processing or after
    it. Its `version` goes up with every new one: fetch the preview when it changes."""


class BundleImportResponse(ScanResponse):
    """POST /api/scans/bundle: the imported scan (a new id), and what its bundle said."""

    mode: Literal["AR", "Live", "Upload"]
    """How it was recorded: from bundle.json, else from its files (xr/: AR, live/: Live)."""
    name: str | None = None
    """Its name in My scans where it was downloaded, if the bundle carries one."""
    source_id: str | None = None
    """Its id where it was downloaded, if the bundle carries one. Not reused: an imported scan
    always gets a new id, so a page can tell from this that the person has it already."""
    bundle_version: int


class FrameResponse(BaseModel):
    name: str
    num_frames: int


class ComparisonRequest(BaseModel):
    before: str
    after: str
    """Scan ids. Both scans must have the status `ok`."""


class Transform(BaseModel):
    """Places the after scan in the before scan's coordinates: p_before = scale * rotation @ p_after + translation."""

    scale: float
    rotation: list[list[float]]
    translation: Point


class ComparisonResponse(BaseModel):
    id: str
    before: str
    after: str
    status: ComparisonStatus
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    changes: list[Change] | None = None
    """In before-scan coordinates. `[]` means: compared, nothing changed. `None` means: not compared (yet, or it failed)."""
    after_to_before: Transform | None = None
    error: ScanError | None = None
    """Set when the status is `failed`: `alignment_failed` or `internal_error`."""
