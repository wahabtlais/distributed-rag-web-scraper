"""Integration tests for API auth and rate limiting (IMPLEMENTATION_PLAN.md
Task 7.2) — real Redis. Rate-limit counters are cleared before each test
since Redis persists across the whole test session.
"""

from collections.abc import Iterator

import pytest
import redis as redis_lib
from fastapi.testclient import TestClient

import ragcrawl.api.routers.crawl as crawl_router
from ragcrawl.core.config import get_settings

pytestmark = pytest.mark.integration

_API_KEY = "test-key"
_HEADERS = {"X-API-Key": _API_KEY}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engine) -> Iterator[TestClient]:  # noqa: ANN001
    monkeypatch.setenv("API_KEY", _API_KEY)
    monkeypatch.setenv("API_RATE_LIMIT_RPS", "3")
    get_settings.cache_clear()
    monkeypatch.setattr(crawl_router.admit_seed_urls, "delay", lambda *a, **k: None)
    from ragcrawl.api.main import create_app

    redis_client = redis_lib.Redis.from_url(get_settings().redis_url)
    for key in redis_client.keys("ratelimit:*"):
        redis_client.delete(key)
    redis_client.close()

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def _create(client: TestClient):  # noqa: ANN201
    return client.post(
        "/api/v1/crawl",
        json={"name": "x", "seed_urls": ["https://example.com/"]},
        headers=_HEADERS,
    )


def test_missing_key_is_401(client: TestClient) -> None:
    response = client.post(
        "/api/v1/crawl", json={"name": "x", "seed_urls": ["https://example.com/"]}
    )

    assert response.status_code == 401


def test_valid_key_is_accepted(client: TestClient) -> None:
    response = _create(client)

    assert response.status_code == 202


def test_exceeding_the_rate_limit_returns_429_with_retry_after(client: TestClient) -> None:
    for _ in range(3):
        response = _create(client)
        assert response.status_code == 202

    response = _create(client)

    assert response.status_code == 429
    assert "Retry-After" in response.headers
    assert int(response.headers["Retry-After"]) >= 1
