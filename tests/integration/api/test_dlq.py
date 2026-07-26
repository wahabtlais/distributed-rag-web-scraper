"""Integration tests for /api/v1/dlq (IMPLEMENTATION_PLAN.md Task 7.7).

``requeue()`` dispatches via ``app.send_task`` (a real broker publish, not
mocked) but these tests never assert the replayed task is *consumed* — that
full round trip (a worker actually picking it up and re-executing the
original task) is already covered end-to-end by
``tests/integration/tasks/test_dlq.py``. Here the API contract under test is
narrower: does the endpoint publish the requeue and flip the row's status.
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import DeadLetterStatus, ErrorType
from ragcrawl.core.models import CrawlJob, DeadLetter, Domain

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


def _seed_dead_letter(
    engine: Engine,
    *,
    error_type: ErrorType = ErrorType.TRANSIENT_NETWORK,
    domain: str | None = None,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    dead_letter_id = uuid.uuid4()
    with session_factory() as session:
        if domain is not None and session.get(Domain, domain) is None:
            session.add(Domain(host=domain))
        if job_id is not None and session.get(CrawlJob, job_id) is None:
            session.add(CrawlJob(id=job_id, name="dlq api test", seed_urls=["https://x/"]))
        session.commit()
    with session_factory() as session:
        session.add(
            DeadLetter(
                id=dead_letter_id,
                task_name="tests.dlq_api.noop_task",
                payload={"args": [], "kwargs": {"url": "https://example.com/x"}},
                url="https://example.com/x",
                domain_id=domain,
                job_id=job_id,
                error_type=error_type,
                error_message="boom",
                attempts=1,
                status=DeadLetterStatus.OPEN,
            )
        )
        session.commit()
    return dead_letter_id


def test_list_dlq_returns_items_and_groups_by_error_type(
    client: TestClient, engine: Engine
) -> None:
    _seed_dead_letter(engine, error_type=ErrorType.TRANSIENT_NETWORK)
    _seed_dead_letter(engine, error_type=ErrorType.TRANSIENT_NETWORK)
    _seed_dead_letter(engine, error_type=ErrorType.PARSE_FAILURE)

    response = client.get("/api/v1/dlq", headers=_HEADERS)

    assert response.status_code == 200
    data = response.json()["data"]
    assert len(data["items"]) >= 3
    groups = {g["error_type"]: g["count"] for g in data["grouped_by_error_type"]}
    assert groups["transient_network"] >= 2
    assert groups["parse_failure"] >= 1


def test_list_dlq_filters_by_error_type(client: TestClient, engine: Engine) -> None:
    domain = f"filter-{uuid.uuid4().hex[:8]}.test"
    _seed_dead_letter(engine, error_type=ErrorType.IP_BLOCK, domain=domain)
    _seed_dead_letter(engine, error_type=ErrorType.PARSE_FAILURE, domain=domain)

    response = client.get(
        "/api/v1/dlq", params={"domain": domain, "error_type": "ip_block"}, headers=_HEADERS
    )

    assert response.status_code == 200
    items = response.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["error_type"] == "ip_block"


def test_list_dlq_requires_api_key(client: TestClient) -> None:
    response = client.get("/api/v1/dlq")

    assert response.status_code == 401


def test_requeue_one_flips_status_to_requeued(client: TestClient, engine: Engine) -> None:
    dead_letter_id = _seed_dead_letter(engine)

    response = client.post(f"/api/v1/dlq/{dead_letter_id}/requeue", headers=_HEADERS)

    assert response.status_code == 200
    assert response.json()["data"]["requeued_ids"] == [str(dead_letter_id)]

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        dead_letter = session.get(DeadLetter, dead_letter_id)
        assert dead_letter is not None
        assert dead_letter.status == DeadLetterStatus.REQUEUED


def test_requeue_one_unknown_id_is_404(client: TestClient) -> None:
    response = client.post(f"/api/v1/dlq/{uuid.uuid4()}/requeue", headers=_HEADERS)

    assert response.status_code == 404


def test_requeue_bulk_only_touches_matching_open_dead_letters(
    client: TestClient, engine: Engine
) -> None:
    domain = f"bulk-{uuid.uuid4().hex[:8]}.test"
    matching_a = _seed_dead_letter(engine, error_type=ErrorType.THROTTLING, domain=domain)
    matching_b = _seed_dead_letter(engine, error_type=ErrorType.THROTTLING, domain=domain)
    other_domain = _seed_dead_letter(engine, error_type=ErrorType.THROTTLING)

    response = client.post(
        "/api/v1/dlq/requeue-bulk",
        headers=_HEADERS,
        json={"error_type": "throttling", "domain": domain},
    )

    assert response.status_code == 200
    requeued_ids = set(response.json()["data"]["requeued_ids"])
    assert requeued_ids == {str(matching_a), str(matching_b)}

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        assert session.get(DeadLetter, matching_a).status == DeadLetterStatus.REQUEUED
        assert session.get(DeadLetter, matching_b).status == DeadLetterStatus.REQUEUED
        assert session.get(DeadLetter, other_domain).status == DeadLetterStatus.OPEN
