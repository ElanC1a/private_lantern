"""API: the HTTP API. Owner: Glib. Endpoints and statuses are described in api/README.md."""

import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware

from api import admin, comparisons, errors, ratelimit, scans, store, twin, xr
from live.app import app as live_app


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.fail_interrupted_jobs()
    yield


app = FastAPI(title="RoomReset API", lifespan=lifespan)

# Rate limits per client address and for the whole server (api/ratelimit.py). Added first, so it
# runs inside the CORS middleware: its 429 carries the CORS headers, and the page can read it.
app.add_middleware(ratelimit.RateLimitMiddleware)

cors_origins = os.getenv("CORS_ORIGINS", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=ratelimit.HEADERS,  # Retry-After is not readable across origins otherwise
)

errors.register(app)  # store.NotFound, bundle.BundleError, worker.Busy as the API's error answers
app.include_router(scans.router)
app.include_router(comparisons.router)
app.include_router(xr.router)  # experimental WebXR pipeline (api/xr.py)
app.include_router(twin.router)  # digital twin, object by object (api/twin.py, backend/twin/)
app.mount("/live", live_app)  # the live scan session over HTTP, /live/http/scans/{id}/...: same process, same scans folder


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.delete("/purge", status_code=204, dependencies=[Depends(admin.require_admin)])
def purge_data() -> Response:
    """Deletes every scan and comparison. Only with the admin token (api/admin.py), else 404."""
    store.purge()
    return Response(status_code=204)
