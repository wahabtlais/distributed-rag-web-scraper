"""Integration tests for /api/v1/crawl (IMPLEMENTATION_PLAN.md Task 2.15).

``admit_seed_urls.delay`` is monkeypatched throughout — real admission
(robots.txt fetches, Redis dedupe/breaker checks) is already covered by
tests/integration/tasks/test_fetch.py; these tests are about the API
layer's own behavior: validation, auth, the response envelope, and the
status/lifecycle state machine.
"""

import time
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

import ragcrawl.api.routers.crawl as crawl_router
from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import CrawlJobStatus
from ragcrawl.core.models import CrawlJob

pytestmark = pytest.mark.integration

_API_KEY = "test-key"
_HEADERS = {"X-API-Key": _API_KEY}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engine) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", _API_KEY)
    # This file makes many fast requests against the same "test-key" — well
    # over the default 10 req/s "cheap" tier (Task 7.2) within one second.
    # Not a production concern, just test-suite volume.
    monkeypatch.setenv("API_RATE_LIMIT_RPS", "1000")
    get_settings.cache_clear()
    monkeypatch.setattr(crawl_router.admit_seed_urls, "delay", lambda *a, **k: None)
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def _create(client: TestClient, **overrides: object) -> dict:
    body = {"name": "test crawl", "seed_urls": ["https://example.com/"], **overrides}
    return client.post("/api/v1/crawl", json=body, headers=_HEADERS)


def test_create_returns_202_with_envelope_and_job_id(client: TestClient) -> None:
    response = _create(client)

    assert response.status_code == 202
    body = response.json()
    assert body["error"] is None
    assert "job_id" in body["data"]
    uuid.UUID(body["data"]["job_id"])  # doesn't raise


def test_create_is_fast_regardless_of_seed_count(client: TestClient) -> None:
    seeds = [f"https://example.com/page-{i}" for i in range(200)]

    start = time.monotonic()
    response = _create(client, seed_urls=seeds)
    elapsed_ms = (time.monotonic() - start) * 1000

    assert response.status_code == 202
    assert elapsed_ms < 200


def test_create_requires_api_key(client: TestClient) -> None:
    response = client.post(
        "/api/v1/crawl", json={"name": "x", "seed_urls": ["https://example.com/"]}
    )

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["status"] == 401


def test_create_rejects_an_invalid_seed_url(client: TestClient) -> None:
    response = _create(client, seed_urls=["not a url"])

    assert response.status_code == 422


def test_create_rejects_an_empty_seed_list(client: TestClient) -> None:
    response = _create(client, seed_urls=[])

    assert response.status_code == 422


def test_get_unknown_job_is_404_problem_json(client: TestClient) -> None:
    response = client.get(f"/api/v1/crawl/{uuid.uuid4()}", headers=_HEADERS)

    assert response.status_code == 404
    assert response.json()["detail"] == "crawl job not found"


def test_get_reflects_progress(client: TestClient, engine) -> None:
    job_id = uuid.UUID(_create(client).json()["data"]["job_id"])
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        job = session.get(CrawlJob, job_id)
        job.fetched = 3
        job.discovered = 5
        job.status = CrawlJobStatus.RUNNING
        session.commit()

    response = client.get(f"/api/v1/crawl/{job_id}", headers=_HEADERS)

    data = response.json()["data"]
    assert data["status"] == "running"
    assert data["fetched"] == 3
    assert data["discovered"] == 5


def test_pause_then_resume_round_trips(client: TestClient) -> None:
    job_id = _create(client).json()["data"]["job_id"]

    paused = client.post(f"/api/v1/crawl/{job_id}/pause", headers=_HEADERS)
    assert paused.status_code == 200
    assert paused.json()["data"]["status"] == "paused"

    resumed = client.post(f"/api/v1/crawl/{job_id}/resume", headers=_HEADERS)
    assert resumed.status_code == 200
    assert resumed.json()["data"]["status"] == "running"


def test_pause_twice_is_rejected_with_409(client: TestClient) -> None:
    job_id = _create(client).json()["data"]["job_id"]
    client.post(f"/api/v1/crawl/{job_id}/pause", headers=_HEADERS)

    response = client.post(f"/api/v1/crawl/{job_id}/pause", headers=_HEADERS)

    assert response.status_code == 409


def test_resume_without_pause_is_rejected(client: TestClient) -> None:
    job_id = _create(client).json()["data"]["job_id"]

    response = client.post(f"/api/v1/crawl/{job_id}/resume", headers=_HEADERS)

    assert response.status_code == 409


def test_cancel_sets_status_and_finished_at(client: TestClient) -> None:
    job_id = _create(client).json()["data"]["job_id"]

    response = client.post(f"/api/v1/crawl/{job_id}/cancel", headers=_HEADERS)

    data = response.json()["data"]
    assert data["status"] == "cancelled"
    assert data["finished_at"] is not None


def test_cancel_from_paused_is_allowed(client: TestClient) -> None:
    job_id = _create(client).json()["data"]["job_id"]
    client.post(f"/api/v1/crawl/{job_id}/pause", headers=_HEADERS)

    response = client.post(f"/api/v1/crawl/{job_id}/cancel", headers=_HEADERS)

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "cancelled"


def test_cancel_twice_is_rejected_with_409(client: TestClient) -> None:
    job_id = _create(client).json()["data"]["job_id"]
    client.post(f"/api/v1/crawl/{job_id}/cancel", headers=_HEADERS)

    response = client.post(f"/api/v1/crawl/{job_id}/cancel", headers=_HEADERS)

    assert response.status_code == 409
