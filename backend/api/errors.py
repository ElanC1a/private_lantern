"""The exceptions the API's modules raise, answered as HTTP errors in one place, with the body every
error has (`{"detail": {"code", "message", "hint"}}`, schemas.http_error), so the routes need no
try/except to translate them.

| Exception | Answer |
|---|---|
| `store.NotFound` | 404 with the code of its kind: `scan_not_found`, `comparison_not_found`, `bundle_upload_not_found` |
| `bundle.BundleError` | its own status and code (an import refused, a full disk, too many uploads) |
| `worker.Busy` | 503 `busy`, `Retry-After: 120` |

A route that needs another answer (which of two scans is missing, say) still catches it itself.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from models import ScanError

from . import bundle, store, worker

NOT_FOUND = {
    "scan": ScanError(code="scan_not_found", message="This scan does not exist.", hint="Create a new scan."),
    "comparison": ScanError(code="comparison_not_found", message="This comparison does not exist.", hint="Create a new comparison."),
    "bundle_upload": ScanError(code="bundle_upload_not_found", message="This upload does not exist (any more).", hint="Upload the zip again."),
}


def _answer(status: int, error: ScanError, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"detail": error.model_dump()}, status_code=status, headers=headers)


def not_found(request: Request, error: store.NotFound) -> JSONResponse:
    return _answer(404, NOT_FOUND[error.kind])


def bundle_error(request: Request, error: bundle.BundleError) -> JSONResponse:
    return _answer(error.status, ScanError(code=error.code, message=error.message, hint=error.hint))


def busy(request: Request, error: worker.Busy) -> JSONResponse:
    """The job queue is full (worker.MAX_QUEUED): nothing was started; the page may try again."""
    error = ScanError(code="busy", message="The server has too much work queued right now.", hint="Try again in a few minutes.")
    return _answer(503, error, {"Retry-After": "120"})


def register(app: FastAPI) -> None:
    app.add_exception_handler(store.NotFound, not_found)
    app.add_exception_handler(bundle.BundleError, bundle_error)
    app.add_exception_handler(worker.Busy, busy)
