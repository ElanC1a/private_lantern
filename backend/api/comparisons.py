"""/api/comparisons: what changed between two scans of the same room."""

from fastapi import APIRouter, Header

from . import admin, store, worker
from .schemas import ComparisonRequest, ComparisonResponse, http_error

router = APIRouter(prefix="/api/comparisons", tags=["comparisons"])


@router.post("", status_code=202)
def create_comparison(request: ComparisonRequest) -> ComparisonResponse:
    """Start comparing two scans in the background. Poll `GET /api/comparisons/{id}`. A pair that
    has a comparison under way or done already gets that one.

    Rejected right away if a scan is not `ok`: a reconstruction problem belongs to the scan, so it
    never shows up as a failed comparison.
    """
    if request.before == request.after:
        raise http_error(422, "same_scan", "Before and after are the same scan.", "Pick two different scans.")
    for which, scan_id in (("before", request.before), ("after", request.after)):
        try:
            status = store.load_scan_state(scan_id).status
        except store.NotFound:
            raise http_error(404, "scan_not_found", f"The {which} scan does not exist.", "Create and process it first.")
        if status != "ok":
            raise http_error(409, "scan_not_ready", f"The {which} scan is {status}.", "Wait until both scans are ok, or record it again.")
    # The same pair asked twice (two tabs, a double tap): the comparison under way, or done, is the
    # answer. A failed one is not: asking again is how a person retries.
    for existing in store.list_comparisons(lambda c: c.before == request.before and c.after == request.after):
        if existing.status == "ok" or (existing.status == "processing" and worker.is_active(worker.comparison_key(existing.id))):
            return existing
    comparison = store.create_comparison(request.before, request.after)
    try:
        worker.enqueue(worker.comparison_key(comparison.id), worker.run_comparison, comparison.id)
    except worker.Busy:
        store.delete_comparison(comparison.id)
        raise
    return comparison


@router.get("")
def list_comparisons(before: str | None = None, after: str | None = None, scan: str | None = None,
                     authorization: str | None = Header(None, include_in_schema=False)) -> list[ComparisonResponse]:
    """The comparisons of one pair (`?before=&after=`) or those a scan is in (`?scan=`, as before or
    after), newest first. All of them only with the admin token (api/admin.py) and no filter at all:
    for anyone else that would hand every scan id on the server (the id is the key,
    docs/design-decisions.md 28). 400 `filter_required` without a filter, and with a wrong or missing
    token, so the answer does not tell that an admin mode exists (nor does /openapi.json: the header
    is left out of it)."""
    if before and after and not scan:
        return store.list_comparisons(lambda c: c.before == before and c.after == after)
    if scan and not before and not after:
        return store.list_comparisons(lambda c: scan in (c.before, c.after))
    if before is None and after is None and scan is None and admin.is_admin(authorization):
        return store.list_comparisons()
    raise http_error(400, "filter_required", "Say which comparisons: ?before=<id>&after=<id>, or ?scan=<id>.",
                     "The server does not list every comparison.")


@router.get("/{comparison_id}")
def get_comparison(comparison_id: str) -> ComparisonResponse:
    return store.load_comparison(comparison_id)  # 404 `comparison_not_found` (api/errors.py)
