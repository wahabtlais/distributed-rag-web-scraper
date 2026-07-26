"""Tests for ragcrawl.frontier.breaker (IMPLEMENTATION_PLAN.md Task 2.5).

Uses hand-written in-memory fakes for Redis and the Lua script registry,
monkeypatched in via breaker._redis / breaker._registry, so this stays a
genuine ``unit`` test despite the module's real I/O.

Note: the fake registry re-implements the probe-claim script's logic in
Python rather than proving real-Redis atomicity — none of this task's
required test cases are concurrency stress tests (unlike Task 2.3's
20-thread test), so a faithful sequential port is an honest match for
what's actually being asserted here. See docs/DECISIONS.md.
"""

import time
from typing import Any

import pytest

import ragcrawl.frontier.breaker as breaker
from ragcrawl.core.enums import BreakerState

pytestmark = pytest.mark.unit

HOST = "example.com"
BREAKER_KEY = f"breaker:{HOST}"


class _FakeRedis:
    def __init__(self) -> None:
        self._hashes: dict[str, dict[str, str]] = {}

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self._hashes.get(key, {}))

    def hset(
        self,
        key: str,
        field: str | None = None,
        value: object | None = None,
        mapping: dict[str, object] | None = None,
    ) -> None:
        bucket = self._hashes.setdefault(key, {})
        if mapping:
            bucket.update({k: str(v) for k, v in mapping.items()})
        if field is not None:
            bucket[field] = str(value)


class _FakeLuaRegistry:
    """Faithful Python port of breaker._PROBE_SCRIPT, against the same
    in-memory fake hash store."""

    def __init__(self, fake_redis: _FakeRedis) -> None:
        self._redis = fake_redis

    def run(self, name: str, keys: list[str], args: list[Any]) -> str:
        key = keys[0]
        now = float(args[0])
        data = self._redis.hgetall(key)
        state = data.get("state")

        if state is None or state == "closed":
            return "closed"
        if state == "half_open":
            return "denied"

        opened_at = float(data.get("opened_at", 0))
        cooldown = float(data.get("cooldown_seconds", 0))
        if now < opened_at + cooldown:
            return "denied"

        self._redis.hset(key, "state", "half_open")
        return "granted"


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    redis_double = _FakeRedis()
    monkeypatch.setattr(breaker, "_redis", lambda: redis_double)
    monkeypatch.setattr(breaker, "_registry", lambda: _FakeLuaRegistry(redis_double))
    return redis_double


@pytest.fixture(autouse=True)
def _fake_session_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeSession:
        def __enter__(self) -> "_FakeSession":
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def get(self, model: type, pk: str) -> None:
            return None

        def add(self, obj: Any) -> None:  # noqa: ANN401 - test double, matches Session.add
            pass

        def commit(self) -> None:
            pass

    monkeypatch.setattr(breaker, "_session_factory", lambda: _FakeSession)


def test_closed_by_default(fake_redis: _FakeRedis) -> None:
    result = breaker.check(HOST)
    assert result.allowed is True
    assert result.state == BreakerState.CLOSED


def test_trips_after_five_consecutive_failures(fake_redis: _FakeRedis) -> None:
    for _ in range(5):
        breaker.record_failure(HOST)

    result = breaker.check(HOST)
    assert result.allowed is False
    assert result.state == BreakerState.OPEN


def test_denied_while_open_before_cooldown_elapses(fake_redis: _FakeRedis) -> None:
    for _ in range(5):
        breaker.record_failure(HOST)

    result = breaker.check(HOST)
    assert result.allowed is False
    assert result.retry_after is not None
    assert result.retry_after > 0


def test_half_open_allows_exactly_one_probe(fake_redis: _FakeRedis) -> None:
    # Seed an "open, cooldown already elapsed" state directly, rather than
    # waiting 15 real minutes for record_failure's default cooldown to pass.
    fake_redis.hset(
        BREAKER_KEY,
        mapping={
            "state": "open",
            "consecutive_failures": 5,
            "opened_at": time.time() - 1000,
            "cooldown_seconds": 1,
        },
    )

    first = breaker.check(HOST)
    second = breaker.check(HOST)

    assert first.allowed is True
    assert first.state == BreakerState.HALF_OPEN
    assert second.allowed is False  # the one probe slot is already taken
    assert second.state == BreakerState.HALF_OPEN


def test_success_closes_the_breaker(fake_redis: _FakeRedis) -> None:
    fake_redis.hset(BREAKER_KEY, mapping={"state": "half_open", "cooldown_seconds": 900})

    breaker.record_success(HOST)

    result = breaker.check(HOST)
    assert result.allowed is True
    assert result.state == BreakerState.CLOSED


def test_failure_during_probe_reopens_with_doubled_cooldown(fake_redis: _FakeRedis) -> None:
    fake_redis.hset(
        BREAKER_KEY,
        mapping={"state": "half_open", "opened_at": time.time(), "cooldown_seconds": 900},
    )

    breaker.record_failure(HOST)

    data = fake_redis.hgetall(BREAKER_KEY)
    assert data["state"] == "open"
    assert float(data["cooldown_seconds"]) == 1800  # doubled from 900


def test_success_resets_the_failure_counter(fake_redis: _FakeRedis) -> None:
    breaker.record_failure(HOST)
    breaker.record_failure(HOST)
    assert fake_redis.hgetall(BREAKER_KEY)["consecutive_failures"] == "2"

    breaker.record_success(HOST)

    # Failing once more after a success should count as failure #1 again,
    # not #3 — proving the streak was actually reset, not just closed.
    breaker.record_failure(HOST)
    assert fake_redis.hgetall(BREAKER_KEY)["consecutive_failures"] == "1"
