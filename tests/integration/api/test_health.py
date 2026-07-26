"""Integration tests for ragcrawl.api.main (IMPLEMENTATION_PLAN.md Task 1.11).

Requires a reachable Postgres and Redis for the "up" cases (see
docs/RUNBOOK.md); the "down" case points Redis at an unreachable port
rather than stopping a real container, so it doesn't disturb any other
test relying on shared infrastructure.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from ragcrawl.core.config import get_settings

pytestmark = pytest.mark.integration


@pytest.fixture
def client() -> Iterator[TestClient]:
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_health_is_always_200(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_is_200_when_dependencies_are_up(client: TestClient) -> None:
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"database": True, "redis": True}


def test_ready_is_503_when_redis_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    # 127.0.0.1, not localhost — an unreachable IPv6 attempt would just make
    # this test slow, not correctly exercise the down-detection path.
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        response = test_client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"database": True, "redis": False}
    get_settings.cache_clear()


def test_trace_id_is_generated_and_echoed(client: TestClient) -> None:
    response = client.get("/health")

    assert "X-Trace-Id" in response.headers
    assert len(response.headers["X-Trace-Id"]) == 32  # uuid4().hex


def test_trace_id_is_propagated_from_request_header(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Trace-Id": "caller-supplied-id"})

    assert response.headers["X-Trace-Id"] == "caller-supplied-id"
