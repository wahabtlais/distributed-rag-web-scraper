"""Integration tests for RFC 7807 error handling (IMPLEMENTATION_PLAN.md
Task 7.1). The 401/404/409/422 domain-status mapping is already exercised
by tests/integration/api/test_crawl.py against real endpoints — this file
covers the one path those endpoints never naturally hit: a genuinely
unhandled exception. Built on the real ``create_app()`` (not a bare
FastAPI instance) so the trace-id middleware is actually in the chain.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from ragcrawl.core.config import get_settings

pytestmark = pytest.mark.integration


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", "test-key")
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    app = create_app()

    @app.get("/test-boom")
    async def boom() -> None:
        raise RuntimeError("something broke internally")

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_unhandled_exception_returns_500_with_trace_id_and_no_traceback(
    client: TestClient,
) -> None:
    response = client.get("/test-boom")

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["status"] == 500
    assert body["trace_id"]
    assert body["trace_id"] == response.headers["X-Trace-Id"]
    assert "RuntimeError" not in str(body)
    assert "something broke internally" not in str(body)
    assert "Traceback" not in str(body)
