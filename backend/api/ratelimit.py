"""Rate limits: per client address, by route class, and for the whole server
(docs/design-decisions.md 32).

Every request (but `OPTIONS`, `/healthz` and `/live/healthz`) takes one token from two token
buckets: its client address's bucket for its route class (`route_class`), and the server's one
global bucket. A bucket holds at most `burst` tokens and gains `rate` a second; a request that finds
less than one token in either is answered 429 `rate_limited` with `Retry-After` (when the next token
is there) and is not handled, so it may be sent again as it is. A request refused by its own bucket
takes nothing from the global one, so one client hammering away does not use up everyone's budget.

In memory: the backend is one process (one uvicorn worker, one replica), like the job queue. A
client's buckets are dropped once they are full again (idle long enough that a new bucket would be
the same), and at most `RATE_LIMIT_MAX_CLIENTS` addresses are kept, the least recently seen going
first. The decision is a few arithmetic operations under a lock, with no await inside: safe from
the event loop and from threads alike.

The client address is the connection's, unless the connection comes from a trusted proxy
(`RATE_LIMIT_TRUSTED_PROXIES`; the cluster's ingress): then the right-most address of
`X-Forwarded-For` that is not itself a trusted proxy, else `X-Real-IP`. A client that sends its own
`X-Forwarded-For` straight to the server is not a trusted proxy, so the header is ignored; through
the ingress, its made-up addresses stand left of the one the ingress appends, and are never reached.
IPv6 clients count by their /64 network, which one device can change addresses within.

Settings come from the environment (api/config.py), on every request; parsing them is cached.
"""

import ipaddress
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import parse_qs

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from models import ScanError

from . import config

log = logging.getLogger(__name__)

# ---------- route classes ----------

EXEMPT = {"/healthz", "/live/healthz"}
"""The cluster's probes: never refused, or a busy server would be restarted."""

_ID = r"[^/]+"
ROUTES = [
    # (class, method, path pattern), first match wins; then GET/HEAD are "read", the rest "action".
    ("admin", "DELETE", "/purge"),
    ("admin", "GET", "/api/scans"),  # every scan id (admin.py)
    ("admin", "*", "/api/admin(/.*)?"),
    # Frames and parts: several a second while recording or uploading.
    ("upload", "POST", f"/api/scans/{_ID}/frames"),
    ("upload", "POST", f"/api/xr/scans/{_ID}/frames"),
    ("upload", "POST", f"/live/http/scans/{_ID}/frames"),
    ("upload", "PUT", f"/api/scans/{_ID}/video"),
    ("upload", "PUT", f"/api/scans/bundle/uploads/{_ID}"),
    # What starts work for the job queue or the disk: a scan, a zip import, processing, a comparison.
    ("start", "POST", "/api/scans"),
    ("start", "POST", "/api/xr/scans"),
    ("start", "POST", "/api/scans/bundle"),
    ("start", "POST", "/api/scans/bundle/uploads"),
    ("start", "POST", f"/api/scans/{_ID}/process"),
    ("start", "POST", f"/api/scans/{_ID}/video/process"),
    ("start", "POST", f"/api/xr/scans/{_ID}/process"),
    ("start", "POST", "/api/comparisons"),
    ("start", "POST", "/api/twin/comparisons"),
    ("start", "POST", f"/api/twin/scans/{_ID}/scene"),
]
_ROUTES = [(name, method, re.compile(pattern)) for name, method, pattern in ROUTES]
CLASSES = ("upload", "read", "action", "start", "admin")

FILTERS = ("before", "after", "scan")


def route_class(method: str, path: str, query: bytes | str = b"") -> str | None:
    """The class whose budget a request takes from, or None for one that is never limited."""
    if method == "OPTIONS" or path in EXEMPT:  # a CORS preflight; the CORS middleware answers it anyway
        return None
    if len(path) > 1:
        path = path.rstrip("/")
    for name, route_method, pattern in _ROUTES:
        if route_method in ("*", method) and pattern.fullmatch(path):
            return name
    if method in ("GET", "HEAD"):
        if path == "/api/comparisons" and not _filtered(query):
            return "admin"  # without a filter: the list of every comparison, for the admin only
        return "read"
    return "action"


def _filtered(query: bytes | str) -> bool:
    if isinstance(query, bytes):
        query = query.decode("latin-1")
    return any(key in FILTERS for key in parse_qs(query, keep_blank_values=True))


# ---------- settings ----------


@dataclass(frozen=True)
class Limit:
    rate: float  # tokens a second
    burst: float  # the bucket's size

    @property
    def refill_s(self) -> float:
        """Seconds an empty bucket takes to be full again."""
        return self.burst / self.rate


UNITS = {"s": 1, "m": 60, "h": 3600}
_LIMIT = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*([smh])\s*(?:,\s*(\d+))?")


def parse_limit(text: str) -> Limit | None:
    """`20/s`, `30/m,10`, `off` (None: no limit). A burst defaults to the count: `30/m` lets 30 go
    at once, then one every 2 seconds."""
    text = text.strip().lower()
    if text in config.OFF:
        return None
    match = _LIMIT.fullmatch(text)
    if not match:
        raise ValueError(f"rate limit {text!r}: expected <n>/<s|m|h>[,<burst>] or off")
    count, unit, burst = match.groups()
    count = float(count)
    if count <= 0:
        return None
    return Limit(rate=count / UNITS[unit], burst=float(burst) if burst else max(1.0, count))


@dataclass(frozen=True)
class Settings:
    limits: dict  # class → Limit | None
    global_limit: Limit | None
    trusted: tuple  # ip networks
    max_clients: int


def _parse_or_default(name: str, text: str) -> Limit | None:
    """A typo in a variable must not take the API down: it is logged, and the default applies."""
    try:
        return parse_limit(text)
    except ValueError as error:
        var, default = config.RATE_LIMITS[name]
        log.error("%s: %s; using the default %s", var, error, default)
        return parse_limit(default)


def _networks(text: str) -> tuple:
    networks = []
    for net in filter(None, (net.strip() for net in text.split(","))):
        try:
            networks.append(ipaddress.ip_network(net, strict=False))
        except ValueError:
            log.error("RATE_LIMIT_TRUSTED_PROXIES: %r is no address or network; left out", net)
    return tuple(networks)


@lru_cache(maxsize=8)
def _settings(limits: tuple, trusted: str, max_clients: int) -> Settings:
    parsed = {name: _parse_or_default(name, text) for name, text in limits}
    return Settings(
        limits={name: parsed[name] for name in CLASSES},
        global_limit=parsed["global"],
        trusted=_networks(trusted),
        max_clients=max(1, max_clients),
    )


def settings() -> Settings:
    """The settings from the environment (api/config.py), as they are now."""
    return _settings(tuple(config.rate_limits().items()), config.rate_limit_trusted_proxies(), config.rate_limit_max_clients())


# ---------- the client's address ----------


def _ip(value: str):
    """The address in a header entry or connection host (`1.2.3.4`, `1.2.3.4:5`, `[::1]:5`), or None."""
    value = value.strip().strip('"')
    if value.startswith("["):
        value = value[1 : value.find("]")] if "]" in value else value
    elif value.count(":") == 1:
        value = value.split(":")[0]
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    return (ip.ipv4_mapped or ip) if ip.version == 6 else ip


def _trusted(ip, trusted: tuple) -> bool:
    return ip is not None and any(ip in net for net in trusted)


def client_ip(peer: str | None, headers: list[tuple[bytes, bytes]], trusted: tuple) -> str:
    """Who sent the request: the connection's address, or behind a trusted proxy the client it names."""
    peer_ip = _ip(peer or "")
    if not _trusted(peer_ip, trusted):
        return str(peer_ip) if peer_ip else (peer or "unknown")
    forwarded = [value.decode("latin-1") for name, value in headers if name == b"x-forwarded-for"]
    hops = [hop for value in forwarded for hop in value.split(",")]
    for hop in reversed(hops):  # right to left: the right-most entries were added by our own proxies
        ip = _ip(hop)
        if ip is None:
            break  # garbage the proxy did not write: stop at the last proxy that was trusted
        if not _trusted(ip, trusted):
            return str(ip)
    if not hops:
        real = next((value.decode("latin-1") for name, value in headers if name == b"x-real-ip"), None)
        if real and (ip := _ip(real)) is not None:
            return str(ip)
    return str(peer_ip)  # only trusted proxies on the way: the nearest one stands for the client


def client_key(address: str) -> str:
    """The bucket's key: the address, or for IPv6 its /64 network."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return address


# ---------- the buckets ----------


@dataclass(frozen=True)
class Refusal:
    scope: str  # "client" or "global"
    retry_after: int  # seconds, at least 1
    limit: Limit


class RateLimiter:
    """Token buckets per (client, class) and one global bucket. `clock`: seconds, monotonic;
    tests pass their own."""

    SWEEP_S = 30.0  # how often full buckets are dropped

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._clients: OrderedDict[str, dict[str, list[float]]] = OrderedDict()  # least recently seen first
        self._global: list[float] | None = None  # [tokens, time]
        self._swept = clock()
        self._logged: dict[str, float] = {}

    def __len__(self) -> int:
        return len(self._clients)

    @staticmethod
    def _level(bucket: list[float] | None, limit: Limit, now: float) -> float:
        if bucket is None:
            return limit.burst
        return min(limit.burst, bucket[0] + (now - bucket[1]) * limit.rate)

    def take(self, client: str, route: str, settings: Settings) -> Refusal | None:
        """One request of `client` on a route of class `route`: None if it may go, else why not."""
        limit, global_limit = settings.limits.get(route), settings.global_limit
        with self._lock:
            now = self.clock()
            if now - self._swept >= self.SWEEP_S:
                self._sweep(now, settings)
            own = None
            if limit is not None:
                buckets = self._clients.get(client)
                if buckets is None:
                    buckets = self._clients[client] = {}
                    while len(self._clients) > settings.max_clients:
                        self._clients.popitem(last=False)
                else:
                    self._clients.move_to_end(client)
                own = self._level(buckets.get(route), limit, now)
                if own < 1:
                    buckets[route] = [own, now]
                    return Refusal("client", _wait(own, limit), limit)
            shared = None
            if global_limit is not None:
                shared = self._level(self._global, global_limit, now)
                if shared < 1:
                    self._global = [shared, now]
                    return Refusal("global", _wait(shared, global_limit), global_limit)
                self._global = [shared - 1, now]
            if limit is not None:
                buckets[route] = [own - 1, now]
            return None

    def _sweep(self, now: float, settings: Settings) -> None:
        """Drops the clients whose buckets are all full again: a new bucket would be the same."""
        self._swept = now
        for client, buckets in list(self._clients.items()):
            if all(settings.limits.get(route) is None or self._level(bucket, settings.limits[route], now) >= settings.limits[route].burst
                   for route, bucket in buckets.items()):
                del self._clients[client]
        self._logged = {key: at for key, at in self._logged.items() if now - at < 60}

    def should_log(self, key: str) -> bool:
        """At most one log line a minute per client (or for the global limit)."""
        with self._lock:
            now = self.clock()
            if now - self._logged.get(key, -math.inf) < 60:
                return False
            self._logged[key] = now
            return True


def _wait(level: float, limit: Limit) -> int:
    """Whole seconds until the bucket holds a token again."""
    return max(1, math.ceil((1 - level) / limit.rate))


limiter = RateLimiter()
"""The process's limiter. Tests replace it (with a clock of their own) by monkeypatching this name."""


# ---------- the middleware ----------

REFUSALS = {
    "client": ScanError(code="rate_limited", message="Too many requests from your address in a short time.",
                        hint="Wait a few seconds; the page tries again by itself."),
    "global": ScanError(code="rate_limited", message="The server is getting too many requests right now.",
                        hint="Wait a few seconds; the page tries again by itself."),
}

HEADERS = ["Retry-After", "RateLimit-Limit", "RateLimit-Remaining", "RateLimit-Reset"]
"""What a 429 carries; main.py lets the page read them across origins (CORS expose_headers)."""


def refused(refusal: Refusal) -> JSONResponse:
    """429 with the body every error has (`{"detail": {"code", "message", "hint"}}`)."""
    headers = {
        "Retry-After": str(refusal.retry_after),
        "RateLimit-Limit": str(int(refusal.limit.burst)),
        "RateLimit-Remaining": "0",
        "RateLimit-Reset": str(refusal.retry_after),
    }
    return JSONResponse({"detail": REFUSALS[refusal.scope].model_dump()}, status_code=429, headers=headers)


class RateLimitMiddleware:
    """Pure ASGI, before the routes and the mounted live service, inside the CORS middleware (so a
    429 has its CORS headers and the page can read it). Off with `RATE_LIMIT_ENABLED=0`."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not config.flag("RATE_LIMIT_ENABLED"):
            return await self.app(scope, receive, send)
        route = route_class(scope["method"], scope["path"], scope.get("query_string", b""))
        if route is None:
            return await self.app(scope, receive, send)
        current = settings()
        peer = scope.get("client")
        address = client_ip(peer[0] if peer else None, scope.get("headers", []), current.trusted)
        key = client_key(address)
        refusal = limiter.take(key, route, current)
        if refusal is None:
            return await self.app(scope, receive, send)
        who = key if refusal.scope == "client" else "global"
        if limiter.should_log(who):
            log.warning("rate limited (%s, %s): %s %s from %s, retry after %d s", refusal.scope, route,
                        scope["method"], scope["path"], key, refusal.retry_after)
        await refused(refusal)(scope, receive, send)
