"""Where scans and comparisons live on disk, and the ids that name them.

Read from the environment on every call, so tests can point them at a temporary directory.
"""

import os
import re
import secrets
from pathlib import Path

ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
"""Same rule as the live service, so an id can never be a path like `../x`."""


def scans_dir() -> Path:
    """One directory per recording, shared with the live service."""
    return Path(os.getenv("SCANS_DIR", "data/scans"))


def comparisons_dir() -> Path:
    """One `<id>.json` file per comparison."""
    return Path(os.getenv("COMPARISONS_DIR", "data/comparisons"))


def new_id() -> str:
    """Random, so nobody can guess the id of someone else's room: 64 hex characters (256 bits) from
    the operating system's CSPRNG. Ids from before 9 Dec 2026 have 32 (uuid4); they keep working,
    since every id is only checked against `ID_PATTERN`, never its length or alphabet."""
    return secrets.token_hex(32)


OFF = ("0", "false", "no", "off")


def flag(name: str) -> bool:
    """A switch from the environment: on unless set to 0, false, no or off (any case, spaces
    ignored). Read on every call, so a switch needs no restart in tests.

    - `TWIN_ENABLED`: the twin's routes (api/twin.py).
    - `CHANGES_FLOOR_PLANE`: the comparison's one switch, see `compare_options`.
    """
    return os.getenv(name, "").strip().lower() not in OFF


COMPARE_SWITCHES = {
    "floor_plane": "CHANGES_FLOOR_PLANE",
}
"""`CompareOptions` field → the variable that switches it (changes/options.py says what it does).
Off gives that part of the comparison exactly as before it. The other `CHANGES_*` switches were
removed on 9 Dec 2026: their behaviour (the default) is the only one."""


def compare_options():
    """The comparison's options from `CHANGES_FLOOR_PLANE`, on by default."""
    from changes.options import CompareOptions  # here, so the API's config does not load numpy for every import

    return CompareOptions(**{field: flag(name) for field, name in COMPARE_SWITCHES.items()})


def admin_token() -> str:
    """`ADMIN_TOKEN`: the secret for the routes meant for whoever runs the server, not for the page
    (`DELETE /purge`, `GET /api/scans`; api/admin.py). Unset or empty: those routes do not exist."""
    return os.getenv("ADMIN_TOKEN", "").strip()


RATE_LIMITS = {
    "global": ("RATE_LIMIT_GLOBAL", "200/s,1000"),
    "upload": ("RATE_LIMIT_UPLOAD", "20/s,100"),
    "read": ("RATE_LIMIT_READ", "40/s,400"),
    "action": ("RATE_LIMIT_ACTION", "10/s,50"),
    "start": ("RATE_LIMIT_START", "30/m"),
    "admin": ("RATE_LIMIT_ADMIN", "10/m"),
}
"""Route class → (variable, default) of its rate limit (api/ratelimit.py): `<n>/<s|m|h>[,<burst>]`,
n requests per second, minute or hour, at most `burst` at once (default n); `off` lifts it.
`global` is the whole server's, all clients together; the others are per client address.
Why these numbers: docs/design-decisions.md 32."""

TRUSTED_PROXIES = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"
"""Loopback and the private ranges: the cluster's ingress reaches the pod from one of them."""


def rate_limits() -> dict[str, str]:
    """`RATE_LIMIT_<CLASS>` as set, else its default, for every class of `RATE_LIMITS`."""
    return {name: os.getenv(var, default).strip() for name, (var, default) in RATE_LIMITS.items()}


def rate_limit_trusted_proxies() -> str:
    """`RATE_LIMIT_TRUSTED_PROXIES`: comma-separated addresses or networks whose `X-Forwarded-For`
    (else `X-Real-IP`) names the client; anyone else's is ignored. Empty: trust none."""
    return os.getenv("RATE_LIMIT_TRUSTED_PROXIES", TRUSTED_PROXIES).strip()


def rate_limit_max_clients() -> int:
    """`RATE_LIMIT_MAX_CLIENTS`: client addresses tracked at most (default 10,000; idle ones go first)."""
    value = os.getenv("RATE_LIMIT_MAX_CLIENTS", "").strip()
    return int(value) if value.isdigit() else 10000
