"""api/ratelimit.py: per-address and global rate limits, route classes, the 429, the client's address
behind the ingress, and that idle clients are forgotten. A clock of the test's own: nothing waits."""

import ipaddress

import pytest
from fastapi.testclient import TestClient

from api import ratelimit
from api.ratelimit import Limit, RateLimiter, client_ip, client_key, parse_limit, route_class
from main import app


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def settings(monkeypatch, **limits) -> ratelimit.Settings:
    """The settings with these classes' limits (`read="3/s"`, `global_="10/s"`), the rest off."""
    for name, (var, _) in ratelimit.config.RATE_LIMITS.items():
        monkeypatch.setenv(var, limits.get(name, limits.get(f"{name}_", "off")))
    return ratelimit.settings()


@pytest.fixture
def clock(monkeypatch) -> Clock:
    """Limits on, with a fresh limiter on a clock that moves only when the test moves it."""
    clock = Clock()
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "1")
    monkeypatch.setattr(ratelimit, "limiter", RateLimiter(clock))
    return clock


@pytest.fixture
def limited(client, clock, monkeypatch):
    """The API with small limits, so a test reaches them in a few requests."""
    settings(monkeypatch, read="3/s", upload="5/s", start="2/m", action="4/s", admin="1/m", global_="100/s")
    return client


def from_address(address: str) -> TestClient:
    """A client whose requests come from this address (the connection's, no proxy)."""
    return TestClient(app, client=(address, 40000))


# ---------- the limits ----------


def test_parse_limit():
    assert parse_limit("20/s") == Limit(rate=20, burst=20)
    assert parse_limit("30/m") == Limit(rate=0.5, burst=30)
    assert parse_limit("30/m,10") == Limit(rate=0.5, burst=10)
    assert parse_limit(" 2 / h , 1 ") == Limit(rate=2 / 3600, burst=1)
    assert parse_limit("off") is None and parse_limit("0") is None and parse_limit("0/s") is None
    with pytest.raises(ValueError):
        parse_limit("fast")


def test_the_defaults_parse(monkeypatch):
    for var, _ in ratelimit.config.RATE_LIMITS.values():
        monkeypatch.delenv(var, raising=False)
    current = ratelimit.settings()
    assert current.limits["upload"].rate == 20 and current.limits["read"].burst == 400
    assert current.global_limit == Limit(rate=200, burst=1000)
    assert ipaddress.ip_address("10.42.0.17") in current.trusted[2]  # a pod address: the ingress


def test_a_typo_falls_back_to_the_default(monkeypatch, caplog):
    monkeypatch.setenv("RATE_LIMIT_READ", "fast")
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXIES", "10.0.0.0/8, ingress")
    monkeypatch.setenv("RATE_LIMIT_MAX_CLIENTS", "many")
    current = ratelimit.settings()
    assert current.limits["read"] == Limit(rate=40, burst=400)
    assert current.trusted == (ipaddress.ip_network("10.0.0.0/8"),)
    assert current.max_clients == 10000
    assert "RATE_LIMIT_READ" in caplog.text and "ingress" in caplog.text


def test_per_address_limit_and_its_reset(clock, monkeypatch):
    limiter, current = ratelimit.limiter, settings(monkeypatch, read="3/s")
    assert [limiter.take("1.1.1.1", "read", current) for _ in range(3)] == [None] * 3
    refusal = limiter.take("1.1.1.1", "read", current)
    assert refusal.scope == "client" and refusal.retry_after == 1
    assert limiter.take("2.2.2.2", "read", current) is None  # another address has its own budget
    clock.now += 1 / 3  # one token back
    assert limiter.take("1.1.1.1", "read", current) is None
    assert limiter.take("1.1.1.1", "read", current) is not None
    clock.now += 10  # a full bucket again, and no more than that
    assert [limiter.take("1.1.1.1", "read", current) for _ in range(4)].count(None) == 3


def test_retry_after_is_when_the_next_token_comes(clock, monkeypatch):
    limiter, current = ratelimit.limiter, settings(monkeypatch, start="30/m,2")
    limiter.take("1.1.1.1", "start", current)
    limiter.take("1.1.1.1", "start", current)
    assert limiter.take("1.1.1.1", "start", current).retry_after == 2  # one every 2 s
    clock.now += 1.5
    assert limiter.take("1.1.1.1", "start", current).retry_after == 1


def test_global_limit_counts_every_address(clock, monkeypatch):
    limiter, current = ratelimit.limiter, settings(monkeypatch, read="100/s", global_="5/s")
    answers = [limiter.take(f"10.0.0.{i}", "read", current) for i in range(6)]
    assert answers[:5] == [None] * 5 and answers[5].scope == "global"
    clock.now += 0.2
    assert limiter.take("10.0.0.99", "read", current) is None


def test_a_client_over_its_own_limit_does_not_use_up_the_global_one(clock, monkeypatch):
    limiter, current = ratelimit.limiter, settings(monkeypatch, read="2/s", global_="5/s")
    refused = [limiter.take("6.6.6.6", "read", current) for _ in range(50)]
    assert refused.count(None) == 2  # the other 48 took nothing from the server's bucket
    assert [limiter.take("7.7.7.7", "read", current) for _ in range(2)] == [None, None]


def test_by_default_one_client_s_burst_leaves_the_global_budget_to_the_others(clock, monkeypatch):
    for var, _ in ratelimit.config.RATE_LIMITS.values():
        monkeypatch.delenv(var, raising=False)
    limiter, current = ratelimit.limiter, ratelimit.settings()
    for route in ("read", "upload", "action", "start"):  # everything one address may send at once
        while limiter.take("6.6.6.6", route, current) is None:
            pass
    assert limiter.take("7.7.7.7", "upload", current) is None  # another person's frame still goes up


def test_classes_have_their_own_buckets(clock, monkeypatch):
    limiter, current = ratelimit.limiter, settings(monkeypatch, read="2/s", upload="3/s")
    assert [limiter.take("1.1.1.1", "read", current) for _ in range(3)][2] is not None
    assert [limiter.take("1.1.1.1", "upload", current) for _ in range(3)] == [None] * 3  # frames still go up
    assert limiter.take("1.1.1.1", "action", current) is None  # off: no limit


# ---------- route classes ----------


@pytest.mark.parametrize("method, path, query, expected", [
    ("POST", "/api/xr/scans/abc/frames", "", "upload"),
    ("POST", "/api/scans/abc/frames", "", "upload"),
    ("POST", "/live/http/scans/abc/frames", "", "upload"),
    ("PUT", "/api/scans/abc/video", "offset=0", "upload"),
    ("PUT", "/api/scans/bundle/uploads/u1", "offset=8388608", "upload"),
    ("GET", "/api/scans/abc", "", "read"),
    ("GET", "/api/scans/abc/preview", "", "read"),
    ("GET", "/live/http/scans/abc/messages", "", "read"),
    ("GET", "/api/comparisons", "before=a&after=b", "read"),
    ("GET", "/api/comparisons", "scan=a", "read"),
    ("GET", "/api/comparisons/c1", "", "read"),
    ("POST", "/api/scans", "", "start"),
    ("POST", "/api/scans/", "", "start"),
    ("POST", "/api/xr/scans", "", "start"),
    ("POST", "/api/scans/bundle", "", "start"),
    ("POST", "/api/scans/bundle/uploads", "size=10", "start"),
    ("POST", "/api/scans/abc/process", "", "start"),
    ("POST", "/api/scans/abc/video/process", "", "start"),
    ("POST", "/api/xr/scans/abc/process", "", "start"),
    ("POST", "/api/comparisons", "", "start"),
    ("POST", "/api/twin/comparisons", "", "start"),
    ("POST", "/api/twin/scans/abc/scene", "", "start"),
    ("POST", "/api/xr/scans/abc/session", "", "action"),
    ("POST", "/api/xr/scans/abc/map", "", "action"),
    ("POST", "/api/scans/bundle/uploads/u1/finish", "", "action"),
    ("POST", "/live/http/scans/abc/start", "", "action"),
    ("DELETE", "/api/scans/abc", "", "action"),
    ("DELETE", "/purge", "", "admin"),
    ("GET", "/api/scans", "", "admin"),
    ("GET", "/api/comparisons", "", "admin"),
    ("GET", "/api/admin/comparisons", "", "admin"),
    ("GET", "/healthz", "", None),
    ("GET", "/live/healthz", "", None),
    ("OPTIONS", "/api/xr/scans/abc/frames", "", None),
])
def test_route_classes(method, path, query, expected):
    assert route_class(method, path, query.encode()) == expected


def test_recording_goes_on_while_the_status_polls_are_limited(limited):
    for _ in range(3):
        assert limited.get("/api/scans/nope").status_code == 404
    assert limited.get("/api/scans/nope").status_code == 429
    assert limited.post("/api/scans/nope/frames").status_code != 429  # the upload class has its own budget


def test_probes_are_never_limited(limited, monkeypatch):
    settings(monkeypatch, read="1/m", global_="1/m")
    assert all(limited.get("/healthz").status_code == 200 for _ in range(20))


# ---------- the answer ----------


def test_429_has_the_error_shape_and_retry_after(limited):
    for _ in range(2):
        assert limited.post("/api/comparisons", json={"before": "a", "after": "b"}).status_code != 429
    res = limited.post("/api/comparisons", json={"before": "a", "after": "b"})
    assert res.status_code == 429
    detail = res.json()["detail"]
    assert detail["code"] == "rate_limited" and detail["message"] and detail["hint"]
    assert res.headers["Retry-After"] == "30"  # 2/m: the next one in 30 s
    assert res.headers["RateLimit-Limit"] == "2" and res.headers["RateLimit-Remaining"] == "0"


def test_the_page_can_read_retry_after_across_origins(limited):
    headers = {"Origin": "https://roomreset.example"}
    for _ in range(3):
        limited.get("/api/scans/nope", headers=headers)
    res = limited.get("/api/scans/nope", headers=headers)
    assert res.status_code == 429
    assert res.headers["access-control-allow-origin"] == "*"
    assert "retry-after" in res.headers["access-control-expose-headers"].lower()


def test_the_global_answer_says_the_server_is_busy(client, clock, monkeypatch):
    settings(monkeypatch, read="100/s", global_="2/s")
    for address in ("198.51.100.1", "198.51.100.2"):
        assert from_address(address).get("/api/scans/nope").status_code == 404
    res = from_address("198.51.100.3").get("/api/scans/nope")
    assert res.status_code == 429 and "server" in res.json()["detail"]["message"]


def test_switched_off(client, clock, monkeypatch):
    settings(monkeypatch, read="1/m", global_="1/m")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")
    assert all(client.get("/api/scans/nope").status_code == 404 for _ in range(5))


# ---------- the client's address ----------

TRUSTED = tuple(ipaddress.ip_network(net) for net in ("127.0.0.0/8", "10.0.0.0/8"))


def h(**headers) -> list[tuple[bytes, bytes]]:
    return [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()]


def test_without_a_proxy_the_connection_s_address_counts():
    assert client_ip("203.0.113.7", [], TRUSTED) == "203.0.113.7"


def test_a_client_cannot_name_itself_by_sending_x_forwarded_for():
    """Straight to the server: the header is the client's own, and ignored."""
    assert client_ip("203.0.113.7", h(x_forwarded_for="1.2.3.4", x_real_ip="5.6.7.8"), TRUSTED) == "203.0.113.7"


def test_behind_the_ingress_the_client_it_names_counts():
    assert client_ip("10.42.0.5", h(x_forwarded_for="198.51.100.20"), TRUSTED) == "198.51.100.20"
    assert client_ip("10.42.0.5", h(x_real_ip="198.51.100.21"), TRUSTED) == "198.51.100.21"
    assert client_ip("10.42.0.5", h(x_forwarded_for="198.51.100.20:5555"), TRUSTED) == "198.51.100.20"
    assert client_ip("10.42.0.5", [], TRUSTED) == "10.42.0.5"  # nothing named: the proxy itself


def test_a_spoofed_x_forwarded_for_through_the_ingress_is_skipped():
    """The ingress appends the address it saw: the client's own entries stand left of it."""
    assert client_ip("10.42.0.5", h(x_forwarded_for="1.2.3.4, 198.51.100.20"), TRUSTED) == "198.51.100.20"
    assert client_ip("10.42.0.5", h(x_forwarded_for="10.0.0.1, 198.51.100.20, 10.42.0.9"), TRUSTED) == "198.51.100.20"
    assert client_ip("10.42.0.5", h(x_forwarded_for="garbage, 198.51.100.20"), TRUSTED) == "198.51.100.20"
    assert client_ip("10.42.0.5", h(x_forwarded_for="198.51.100.20, garbage"), TRUSTED) == "10.42.0.5"


def test_the_spoof_through_the_whole_app(client, clock, monkeypatch):
    settings(monkeypatch, read="2/s")
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXIES", "10.0.0.0/8")
    spoofer = from_address("203.0.113.7")
    for i in range(2):
        assert spoofer.get("/api/scans/nope", headers={"X-Forwarded-For": f"1.1.1.{i}"}).status_code == 404
    assert spoofer.get("/api/scans/nope", headers={"X-Forwarded-For": "1.1.1.99"}).status_code == 429  # a new header, the same budget
    ingress = from_address("10.42.0.5")
    for client_address in ("198.51.100.1", "198.51.100.2"):  # two people behind the ingress: a budget each
        assert all(ingress.get("/api/scans/nope", headers={"X-Forwarded-For": client_address}).status_code == 404 for _ in range(2))
    assert ingress.get("/api/scans/nope", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 429


def test_no_trusted_proxies(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXIES", "")
    assert ratelimit.settings().trusted == ()
    assert client_ip("127.0.0.1", h(x_forwarded_for="1.2.3.4"), ()) == "127.0.0.1"


def test_ipv6_counts_by_its_64_network():
    assert client_key("2001:db8:1:2:aaaa::1") == client_key("2001:db8:1:2:bbbb::2") == "2001:db8:1:2::/64"
    assert client_key("203.0.113.7") == "203.0.113.7"
    assert client_ip("::ffff:203.0.113.7", [], TRUSTED) == "203.0.113.7"


# ---------- memory ----------


def test_idle_clients_are_forgotten(clock, monkeypatch):
    limiter, current = ratelimit.limiter, settings(monkeypatch, read="10/s", start="1/m")
    for i in range(100):
        limiter.take(f"10.1.0.{i}", "read", current)
    limiter.take("10.2.0.1", "start", current)  # 60 s to fill again
    assert len(limiter) == 101
    clock.now += RateLimiter.SWEEP_S
    limiter.take("10.3.0.1", "read", current)  # a request after SWEEP_S sweeps
    assert len(limiter) == 2  # the read buckets were full again after 1 s; the start one is not yet
    clock.now += RateLimiter.SWEEP_S + 30
    limiter.take("10.3.0.1", "read", current)
    assert len(limiter) == 1


def test_at_most_max_clients_the_least_recent_go_first(clock, monkeypatch):
    current = settings(monkeypatch, read="1/m")
    monkeypatch.setenv("RATE_LIMIT_MAX_CLIENTS", "50")
    current = ratelimit.settings()
    limiter = ratelimit.limiter
    for i in range(200):
        limiter.take(f"10.1.{i // 250}.{i % 250}", "read", current)
    assert len(limiter) == 50
    assert limiter.take("10.1.0.199", "read", current) is not None  # recent: still remembered, and empty
    assert limiter.take("10.1.0.0", "read", current) is None  # evicted: a fresh bucket
