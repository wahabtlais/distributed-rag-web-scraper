"""Integration tests for /api/v1/domains (IMPLEMENTATION_PLAN.md Task 7.7).

The DoD-flagged case is ``test_patch_rejects_max_rps_faster_than_crawl_delay``
— the API must never let an operator configure a domain to be crawled
faster than its own robots.txt ``Crawl-delay`` permits.
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import RenderPolicy
from ragcrawl.core.models import Domain

pytestmark = pytest.mark.integration

_API_KEY = "test-key"
_HEADERS = {"X-API-Key": _API_KEY}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", _API_KEY)
    monkeypatch.setenv("API_RATE_LIMIT_RPS", "1000")
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def _seed_domain(engine: Engine, **overrides: object) -> str:
    host = f"domain-{uuid.uuid4().hex[:8]}.test"
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(Domain(host=host, **overrides))
        session.commit()
    return host


def test_list_domains(client: TestClient, engine: Engine) -> None:
    host = _seed_domain(engine, max_rps=2.0)

    response = client.get("/api/v1/domains", headers=_HEADERS)

    assert response.status_code == 200
    hosts = {d["host"] for d in response.json()["data"]}
    assert host in hosts


def test_list_domains_requires_api_key(client: TestClient) -> None:
    response = client.get("/api/v1/domains")

    assert response.status_code == 401


def test_patch_applies_allowed_max_rps(client: TestClient, engine: Engine) -> None:
    host = _seed_domain(engine, max_rps=1.0, crawl_delay_seconds=1.0)

    response = client.patch(f"/api/v1/domains/{host}", headers=_HEADERS, json={"max_rps": 1.0})

    assert response.status_code == 200
    assert response.json()["data"]["max_rps"] == 1.0


def test_patch_applies_render_policy_and_concurrency(client: TestClient, engine: Engine) -> None:
    host = _seed_domain(engine)

    response = client.patch(
        f"/api/v1/domains/{host}",
        headers=_HEADERS,
        json={"render_policy": "always", "max_concurrency": 5},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["render_policy"] == RenderPolicy.ALWAYS.value
    assert data["max_concurrency"] == 5


def test_patch_rejects_max_rps_faster_than_crawl_delay(client: TestClient, engine: Engine) -> None:
    # crawl_delay_seconds=2.0 means at most 1 request every 2s (max_rps <= 0.5).
    host = _seed_domain(engine, max_rps=0.5, crawl_delay_seconds=2.0)

    response = client.patch(f"/api/v1/domains/{host}", headers=_HEADERS, json={"max_rps": 5.0})

    assert response.status_code == 422

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        domain = session.get(Domain, host)
        assert domain is not None
        assert domain.max_rps == 0.5  # unchanged


def test_patch_unknown_host_is_404(client: TestClient) -> None:
    response = client.patch(
        "/api/v1/domains/does-not-exist.test", headers=_HEADERS, json={"max_rps": 1.0}
    )

    assert response.status_code == 404


def test_patch_requires_api_key(client: TestClient, engine: Engine) -> None:
    host = _seed_domain(engine)

    response = client.patch(f"/api/v1/domains/{host}", json={"max_rps": 1.0})

    assert response.status_code == 401
