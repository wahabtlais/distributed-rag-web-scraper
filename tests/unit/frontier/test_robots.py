"""Tests for ragcrawl.frontier.robots (IMPLEMENTATION_PLAN.md Task 2.2).

Uses respx to mock the HTTP layer and hand-written in-memory fakes for
Redis/the DB session (monkeypatched in via robots._get_redis /
robots._get_session_factory) — this keeps the suite a genuine ``unit``
test (no real Redis, no real Postgres) despite the module's real I/O.
"""

from typing import Any

import httpx
import pytest
import respx

import ragcrawl.frontier.robots as robots

pytestmark = pytest.mark.unit

USER_AGENT = "ragcrawl-bot/0.1"


class _FakeRedis:
    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self._store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:
        self._store[key] = value


class _FakeSession:
    #: captures every object passed to add(), across all instances this
    #: session factory ever constructs — enough for a test to inspect what
    #: _persist() actually wrote without a real database.
    added: list[Any] = []

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def get(self, model: type, pk: str) -> None:
        return None

    def add(self, obj: Any) -> None:  # noqa: ANN401 - test double, matches Session.add's shape
        _FakeSession.added.append(obj)

    def commit(self) -> None:
        pass


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    redis_double = _FakeRedis()
    monkeypatch.setattr(robots, "_get_redis", lambda: redis_double)
    return redis_double


@pytest.fixture(autouse=True)
def _fake_session_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeSession.added = []
    monkeypatch.setattr(robots, "_get_session_factory", lambda: _FakeSession)


@respx.mock
def test_disallowed_path_is_denied(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
    )
    assert robots.is_allowed("https://example.com/private/secret", USER_AGENT) is False


@respx.mock
def test_allowed_path_is_allowed(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
    )
    assert robots.is_allowed("https://example.com/public", USER_AGENT) is True


@respx.mock
def test_wildcard_agent_rule_applies_to_any_bot(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /admin/\n")
    )
    assert robots.is_allowed("https://example.com/admin/x", "some-other-bot/9.0") is False


@respx.mock
def test_specific_agent_rule_overrides_wildcard(fake_redis: _FakeRedis) -> None:
    # robots.txt declares the bare product token ("ragcrawl-bot"), which is
    # the convention real sites use — RobotFileParser.can_fetch matches
    # against the part of the caller's user-agent string before the first
    # "/", so our full descriptive UA ("ragcrawl-bot/0.1") still matches
    # this correctly.
    body = "User-agent: ragcrawl-bot\nDisallow: /only-for-us/\n\nUser-agent: *\nAllow: /\n"
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(200, text=body))
    assert robots.is_allowed("https://example.com/only-for-us/x", USER_AGENT) is False
    assert robots.is_allowed("https://example.com/only-for-us/x", "other-bot") is True


@respx.mock
def test_crawl_delay_parsed(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 5\n")
    )
    assert robots.crawl_delay("example.com") == 5.0


@respx.mock
def test_crawl_delay_falls_back_to_http_when_https_is_unreachable(fake_redis: _FakeRedis) -> None:
    # crawl_delay() only ever receives a bare host — for a plain-HTTP-only
    # site, blindly assuming https (the pre-fix behavior) would fail every
    # single call forever, since a fetch failure is deliberately never
    # cached (test_fetch_error_is_not_cached below).
    respx.get("https://plain-http-only.test/robots.txt").mock(
        side_effect=httpx.ConnectError("no tls")
    )
    respx.get("http://plain-http-only.test/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 3\n")
    )
    assert robots.crawl_delay("plain-http-only.test") == 3.0


@respx.mock
def test_crawl_delay_is_persisted_to_the_domain_row(fake_redis: _FakeRedis) -> None:
    # GET/PATCH /domains (IMPLEMENTATION_PLAN.md Task 7.7) enforces its
    # "never less polite than robots.txt" DoD against domains.crawl_delay_
    # seconds — that guarantee is empty if nothing ever writes the column.
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 5\n")
    )

    robots.crawl_delay("example.com")

    assert len(_FakeSession.added) == 1
    assert _FakeSession.added[0].crawl_delay_seconds == 5.0


@respx.mock
def test_no_crawl_delay_directive_persists_none(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )

    robots.crawl_delay("example.com")

    assert len(_FakeSession.added) == 1
    assert _FakeSession.added[0].crawl_delay_seconds is None


@respx.mock
def test_crawl_delay_is_none_when_not_specified(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow:\n")
    )
    assert robots.crawl_delay("example.com") is None


@respx.mock
def test_sitemaps_extracted(fake_redis: _FakeRedis) -> None:
    body = (
        "User-agent: *\n"
        "Sitemap: https://example.com/sitemap.xml\n"
        "Sitemap: https://example.com/sitemap2.xml\n"
    )
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(200, text=body))
    assert robots.sitemaps("example.com") == [
        "https://example.com/sitemap.xml",
        "https://example.com/sitemap2.xml",
    ]


@respx.mock
def test_sitemaps_empty_when_none_declared(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    assert robots.sitemaps("example.com") == []


@respx.mock
def test_missing_robots_txt_allows_all(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    assert robots.is_allowed("https://example.com/anything", USER_AGENT) is True


@respx.mock
def test_fetch_error_fails_closed(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(side_effect=httpx.ConnectError("boom"))
    assert robots.is_allowed("https://example.com/anything", USER_AGENT) is False


@respx.mock
def test_server_error_fails_closed(fake_redis: _FakeRedis) -> None:
    respx.get("https://example.com/robots.txt").mock(return_value=httpx.Response(500))
    assert robots.is_allowed("https://example.com/anything", USER_AGENT) is False


@respx.mock
def test_cache_hit_avoids_refetch(fake_redis: _FakeRedis) -> None:
    route = respx.get("https://example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
    )

    first = robots.is_allowed("https://example.com/private/x", USER_AGENT)
    second = robots.is_allowed("https://example.com/public", USER_AGENT)

    assert first is False
    assert second is True
    assert route.call_count == 1


@respx.mock
def test_fetch_error_is_not_cached(fake_redis: _FakeRedis) -> None:
    route = respx.get("https://example.com/robots.txt").mock(side_effect=httpx.ConnectError("boom"))

    robots.is_allowed("https://example.com/x", USER_AGENT)
    robots.is_allowed("https://example.com/y", USER_AGENT)

    # A failed fetch must not be cached — every call should retry, since a
    # cached failure would incorrectly deny access for the full 24h TTL
    # even after the target site recovers.
    assert route.call_count == 2
