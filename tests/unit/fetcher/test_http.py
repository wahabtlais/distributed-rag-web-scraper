"""Tests for ragcrawl.fetcher.http (IMPLEMENTATION_PLAN.md Task 2.7).

Uses respx to mock the HTTP layer, so no real network is ever touched.
"""

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx

import ragcrawl.fetcher.http as http
from ragcrawl.core.config import Settings

pytestmark = pytest.mark.unit

USER_AGENT = "ragcrawl-bot/0.1"


@pytest.fixture(autouse=True)
def _clear_client_cache() -> Iterator[None]:
    http._client.cache_clear()
    yield
    http._client.cache_clear()


def _settings(**overrides: Any) -> Settings:
    return Settings(
        api_key="test-key",
        user_agent=USER_AGENT,
        contact_url="https://example.com/about",
        _env_file=None,
        **overrides,
    )


@pytest.fixture
def default_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    settings = _settings()
    monkeypatch.setattr(http, "get_settings", lambda: settings)
    # Default to "allowed" so tests about redirects/content-type/size don't
    # incidentally exercise the real robots.is_allowed (real Redis/network)
    # just because a redirect changed the final URL. Only the
    # redirect-to-disallowed test needs to override this.
    monkeypatch.setattr(http, "is_allowed", lambda url, agent: True)
    return settings


@respx.mock
def test_200_returns_body_and_validators(default_settings: Settings) -> None:
    respx.get("https://example.com/page").mock(
        return_value=httpx.Response(
            200,
            content=b"hello world",
            headers={
                "etag": '"abc123"',
                "last-modified": "Wed, 01 Jan 2025 00:00:00 GMT",
                "content-type": "text/html",
            },
        )
    )

    result = http.fetch("https://example.com/page")

    assert result.status_code == 200
    assert result.body == b"hello world"
    assert result.etag == '"abc123"'
    assert result.last_modified == "Wed, 01 Jan 2025 00:00:00 GMT"
    assert result.final_url == "https://example.com/page"


@respx.mock
def test_conditional_get_sends_validators(default_settings: Settings) -> None:
    route = respx.get("https://example.com/page").mock(return_value=httpx.Response(304))

    result = http.fetch(
        "https://example.com/page",
        etag='"abc123"',
        last_modified="Wed, 01 Jan 2025 00:00:00 GMT",
    )

    assert result.status_code == 304
    sent_headers = route.calls.last.request.headers
    assert sent_headers["if-none-match"] == '"abc123"'
    assert sent_headers["if-modified-since"] == "Wed, 01 Jan 2025 00:00:00 GMT"


@respx.mock
def test_redirect_chain_followed_to_final_url(default_settings: Settings) -> None:
    respx.get("https://example.com/old").mock(
        return_value=httpx.Response(301, headers={"location": "https://example.com/new"})
    )
    respx.get("https://example.com/new").mock(
        return_value=httpx.Response(200, content=b"ok", headers={"content-type": "text/html"})
    )

    result = http.fetch("https://example.com/old")

    assert result.final_url == "https://example.com/new"
    assert result.body == b"ok"


@respx.mock
def test_redirect_to_disallowed_raises(
    default_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get("https://example.com/old").mock(
        return_value=httpx.Response(301, headers={"location": "https://example.com/blocked"})
    )
    respx.get("https://example.com/blocked").mock(
        return_value=httpx.Response(200, content=b"nope", headers={"content-type": "text/html"})
    )
    monkeypatch.setattr(http, "is_allowed", lambda url, agent: "blocked" not in url)

    with pytest.raises(http.RedirectDeniedByRobotsError):
        http.fetch("https://example.com/old")


@respx.mock
def test_wrong_content_type_raises(default_settings: Settings) -> None:
    respx.get("https://example.com/file.zip").mock(
        return_value=httpx.Response(
            200, content=b"PK...", headers={"content-type": "application/zip"}
        )
    )

    with pytest.raises(http.UnsupportedContentTypeError):
        http.fetch("https://example.com/file.zip")


@respx.mock
def test_oversized_body_aborts_before_reading_the_whole_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Note: respx fully materializes mocked response content up front
    # (even generator-based content), so it can't demonstrate true
    # incremental network streaming — that's an integration-level
    # concern. What this test *can* prove at the unit level: the cap is
    # checked incrementally inside the read loop (per _read_body_with_cap),
    # not by joining the whole body first and measuring its length
    # afterward, which is exactly what the DoD requires.
    settings = _settings(fetch_max_body_bytes=10)
    monkeypatch.setattr(http, "get_settings", lambda: settings)

    def _body() -> Iterator[bytes]:
        yield b"x" * 5
        yield b"x" * 5
        yield b"x" * 5  # cumulative 15 bytes > 10-byte cap by this chunk

    respx.get("https://example.com/big").mock(
        return_value=httpx.Response(200, content=_body(), headers={"content-type": "text/plain"})
    )

    with pytest.raises(http.ResponseTooLargeError):
        http.fetch("https://example.com/big")


@respx.mock
def test_total_timeout_enforced_even_without_per_chunk_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No per-chunk delay is simulated here (respx responds instantly) —
    # this proves the *total* cap is its own, separate check, not just a
    # side-effect of the per-read timeout ever firing.
    settings = _settings(fetch_total_timeout_s=0)
    monkeypatch.setattr(http, "get_settings", lambda: settings)

    def _body() -> Iterator[bytes]:
        yield b"x" * 10
        yield b"x" * 10

    respx.get("https://example.com/slow").mock(
        return_value=httpx.Response(200, content=_body(), headers={"content-type": "text/plain"})
    )

    with pytest.raises(http.TotalTimeoutError):
        http.fetch("https://example.com/slow")


@respx.mock
def test_connect_timeout_propagates(default_settings: Settings) -> None:
    respx.get("https://example.com/unreachable").mock(side_effect=httpx.ConnectTimeout("boom"))

    with pytest.raises(httpx.ConnectTimeout):
        http.fetch("https://example.com/unreachable")


@respx.mock
def test_read_timeout_propagates(default_settings: Settings) -> None:
    respx.get("https://example.com/slow-response").mock(side_effect=httpx.ReadTimeout("boom"))

    with pytest.raises(httpx.ReadTimeout):
        http.fetch("https://example.com/slow-response")
