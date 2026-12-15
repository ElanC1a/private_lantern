"""The live scan service, over plain HTTP: a session per scan under `/http/scans/{scan_id}/...`,
and `GET /healthz`. The API mounts it under /live (see main.py).

Environment:
    SCANS_DIR     directory holding the scan directories, shared with the API (default data/scans)
    CORS_ORIGINS  comma-separated origins allowed to record, or * (default). Checked here as well
                  as by the API's CORS middleware.
"""

import asyncio
import logging
import os
import re
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from models import ScanError
from reconstruction.scan import Scan

from .protocol import Error, Finished, Ready, ServerMessage
from .session import LiveOptions, LiveSession

log = logging.getLogger(__name__)

SCAN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def create_app(scans_dir: Path, options: LiveOptions = LiveOptions(), allowed_origins: list[str] = ["*"]) -> FastAPI:
    app = FastAPI(title="RoomReset live scan")
    active: set[str] = set()  # scans with a session, including one still closing. Per process: fine with one replica.
    sessions: dict[str, _Session] = {}

    def origin_allowed(origin: str | None) -> bool:
        return "*" in allowed_origins or origin in allowed_origins

    def check_scan(scan_id: str) -> Error | None:
        # The API creates the scan directory on POST /api/scans. TODO: also check the scan is still
        # `collecting` once the API's status format is settled.
        if not SCAN_ID.fullmatch(scan_id) or not (scans_dir / scan_id).is_dir():
            return _error("scan_not_found", "This scan does not exist.", "Create a new scan.")
        if scan_id in active and scan_id not in sessions:  # its last session is still closing
            return _error("session_active", "This scan is already being recorded.", "Close the other tab or device.")
        return None

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    # ---------- the session ----------
    # The phone POSTs each frame (one binary message) and gets every message that came up since
    # its last request; between frames it polls GET .../messages.

    async def sweep() -> None:
        """Close sessions whose phone went away without finishing."""
        now = time.monotonic()
        for scan_id, session in list(sessions.items()):
            if now - session.last_seen > HTTP_SESSION_TIMEOUT:
                log.info("closing abandoned live session of scan %s", scan_id)
                await end(scan_id)

    async def end(scan_id: str) -> None:
        session = sessions.pop(scan_id, None)
        if session is not None:
            try:
                await session.close()
            finally:
                active.discard(scan_id)

    def session_for(scan_id: str, request: Request) -> "_Session | JSONResponse":
        if not origin_allowed(request.headers.get("origin")):
            return _answer([_error("origin_not_allowed", "This page may not record scans.", "Open the app from its own address.")], 403)
        session = sessions.get(scan_id)
        if session is None:
            return _answer([_error("session_not_found", "This live session is not open.", "Start the scan again.")], 404)
        session.last_seen = time.monotonic()
        return session

    @app.post("/http/scans/{scan_id}/start")
    async def http_start(scan_id: str, request: Request):
        await sweep()
        if not origin_allowed(request.headers.get("origin")):
            return _answer([_error("origin_not_allowed", "This page may not record scans.", "Open the app from its own address.")], 403)
        if error := check_scan(scan_id):
            return _answer([error], 404 if error.error.code == "scan_not_found" else 409)
        await end(scan_id)  # the same phone starting again (a reload): its old session is stale
        session = _Session(scan_id, LiveSession(Scan(scans_dir / scan_id), options))
        sessions[scan_id] = session
        active.add(scan_id)
        await session.start()
        return _answer(session.drain())

    @app.post("/http/scans/{scan_id}/frames")
    async def http_frame(scan_id: str, request: Request):
        session = session_for(scan_id, request)
        if isinstance(session, JSONResponse):
            return session
        await session.frame(await request.body())
        return _answer(session.drain())

    @app.get("/http/scans/{scan_id}/messages")
    async def http_messages(scan_id: str, request: Request):
        session = session_for(scan_id, request)
        return session if isinstance(session, JSONResponse) else _answer(session.drain())

    @app.post("/http/scans/{scan_id}/finish")
    async def http_finish(scan_id: str, request: Request):
        session = session_for(scan_id, request)
        if isinstance(session, JSONResponse):
            return session
        try:
            await session.finish()
            return _answer(session.drain())
        finally:
            await end(scan_id)

    @app.delete("/http/scans/{scan_id}", status_code=204)
    async def http_cancel(scan_id: str, request: Request):
        session = session_for(scan_id, request)
        if not isinstance(session, JSONResponse):
            await end(scan_id)
        return Response(status_code=204)

    return app


HTTP_SESSION_TIMEOUT = 60.0
"""Seconds without a request after which an HTTP session counts as abandoned (the page polls every second)."""


class _Session:
    """One phone's live session: acknowledges frames, runs an analysis step in the background
    whenever new frames came in, and keeps every message for the phone's next request (`drain`)."""

    def __init__(self, scan_id: str, session: LiveSession):
        self.scan_id = scan_id
        self.session = session
        self.last_seen = time.monotonic()
        self._outbox: list[dict] = []
        self._new_frames = asyncio.Event()
        self._stopping = False
        self._analysis: asyncio.Task | None = None

    def send(self, message: ServerMessage) -> None:
        self._outbox.append(message.model_dump(mode="json"))

    def drain(self) -> list[dict]:
        messages, self._outbox = self._outbox, []
        return messages

    async def start(self) -> None:
        self.send(Ready(scan_id=self.scan_id, frames=len(self.session.scan.frame_names())))
        self._analysis = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            await self._new_frames.wait()
            self._new_frames.clear()
            if self._stopping:
                return
            try:
                progress = await asyncio.to_thread(self.session.analyze)
            except Exception:  # keep receiving frames; the next step may work, process_scan redoes it all anyway
                log.exception("live analysis step of scan %s failed", self.scan_id)
                continue
            self.send(progress)
            self._send_overlay()

    async def frame(self, data: bytes) -> None:
        ack = await asyncio.to_thread(self.session.add_frame, data)
        self.send(ack)
        if ack.accepted:
            self._new_frames.set()

    async def finish(self) -> None:
        """Let the running step finish (COLMAP cannot be interrupted safely), then one final step
        over every frame so the last answer is up to date."""
        await self._stop()
        progress = await asyncio.to_thread(self.session.analyze, True)
        self.send(progress)
        self._send_overlay()
        self.send(Finished(frames=progress.frames, complete=progress.complete))

    async def close(self) -> None:
        """Never leave COLMAP running on the database after the session: process_scan may start next."""
        try:
            await self._stop()
        except Exception:
            log.exception("live analysis of scan %s failed", self.scan_id)
        await asyncio.to_thread(self.session.close)

    async def _stop(self) -> None:
        self._stopping = True
        self._new_frames.set()
        if self._analysis is not None:
            await self._analysis

    def _send_overlay(self) -> None:
        """Structure before pose, so the phone already has the model a new pose refers to."""
        if (structure := self.session.take_structure()) is not None:
            self.send(structure)
        if (pose := self.session.take_pose()) is not None:
            self.send(pose)


def _answer(messages: list, status_code: int = 200) -> JSONResponse:
    return JSONResponse({"messages": [m if isinstance(m, dict) else m.model_dump(mode="json") for m in messages]}, status_code=status_code)


def _error(code: str, message: str, hint: str) -> Error:
    return Error(error=ScanError(code=code, message=message, hint=hint))


app = create_app(
    scans_dir=Path(os.getenv("SCANS_DIR", "data/scans")),
    allowed_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",")],
)
