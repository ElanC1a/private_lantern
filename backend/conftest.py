import pytest


@pytest.fixture(autouse=True)
def no_rate_limits(monkeypatch):
    """Tests send requests faster than any person: the rate limits (api/ratelimit.py) are off unless
    a test turns them on (api/tests/test_ratelimit.py)."""
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")
