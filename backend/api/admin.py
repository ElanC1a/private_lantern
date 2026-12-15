"""Routes for whoever runs the server, not for the page: `DELETE /purge` and `GET /api/scans`, and
`GET /api/comparisons` without a filter.

They undo "the scan id is the key" (docs/design-decisions.md 28): one deletes every scan, the other
lists every id. So they need `Authorization: Bearer <ADMIN_TOKEN>`. Without the token, with a wrong
one, or on a server where `ADMIN_TOKEN` is not set, they answer exactly as a route that does not
exist (404 `{"detail": "Not Found"}`), so nobody can even find out that they are there.

`GET /api/comparisons` is a page route with a filter, so it cannot pretend not to exist: without a
filter it answers 400 `filter_required` unless `is_admin` (api/comparisons.py), the same answer as
before there was an admin mode.
"""

import secrets

from fastapi import Header, HTTPException

from . import config


def is_admin(authorization: str | None) -> bool:
    """Whether an `Authorization` header carries the server's token. Never when `ADMIN_TOKEN` is not
    set or empty."""
    token = config.admin_token()
    given = (authorization or "").encode()
    # compare_digest takes as long whatever the given token is, so it cannot be guessed byte by byte.
    return bool(token) and secrets.compare_digest(given, f"Bearer {token}".encode())


def require_admin(authorization: str | None = Header(None)) -> None:
    """A dependency for the admin routes: 404 unless the request carries the server's token."""
    if not is_admin(authorization):
        raise HTTPException(404, "Not Found")  # FastAPI's own answer for an unknown route
