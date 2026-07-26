"""Integration tests for /api/v1/pages (IMPLEMENTATION_PLAN.md Task 7.3)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, Domain, Page, PageVersion

pytestmark = pytest.mark.integration

_API_KEY = "test-key"
_HEADERS = {"X-API-Key": _API_KEY}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", _API_KEY)
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def _seed_job_and_domain(engine: Engine, *, host: str | None = None) -> tuple[uuid.UUID, str]:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    is_new_host = host is None
    host = host or f"example-{uuid.uuid4().hex[:8]}.test"
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="pages test", seed_urls=[f"https://{host}/"]))
        if is_new_host:
            session.add(Domain(host=host))
        session.commit()
    return job_id, host


def _seed_page(
    engine: Engine,
    job_id: uuid.UUID,
    host: str,
    *,
    state: PageState = PageState.ACTIVE,
    last_changed_at: datetime | None = None,
) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    page_id = uuid.uuid4()
    slug = uuid.uuid4().hex[:8]
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=f"https://{host}/{slug}",
                canonical_url=f"https://{host}/{slug}",
                url_hash=slug,
                state=state,
                last_changed_at=last_changed_at,
            )
        )
        session.commit()
    return page_id


def _seed_page_with_versions(engine: Engine, job_id: uuid.UUID, host: str, count: int) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine, job_id, host)
    version_ids = []
    with session_factory() as session:
        for version_no in range(1, count + 1):
            version_id = uuid.uuid4()
            version_ids.append(version_id)
            session.add(
                PageVersion(
                    id=version_id,
                    page_id=page_id,
                    version_no=version_no,
                    raw_hash=f"raw{version_no}",
                    clean_hash=f"clean{version_no}",
                    raw_html=f"<html>v{version_no}</html>",
                    clean_text=f"version {version_no} text",
                    is_active=(version_no == count),
                )
            )
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version_ids[-1]
        session.commit()
    return page_id


def test_list_filters_by_domain(client: TestClient, engine: Engine) -> None:
    job_id, host_a = _seed_job_and_domain(engine)
    _job_id_b, host_b = _seed_job_and_domain(engine)
    _seed_page(engine, job_id, host_a)
    _seed_page(engine, job_id, host_b)

    response = client.get("/api/v1/pages", params={"domain": host_a}, headers=_HEADERS)

    items = response.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["domain_id"] == host_a


def test_list_filters_by_job(client: TestClient, engine: Engine) -> None:
    job_id_a, host = _seed_job_and_domain(engine)
    job_id_b, _host_b = _seed_job_and_domain(engine, host=host)
    _seed_page(engine, job_id_a, host)
    _seed_page(engine, job_id_b, host)

    response = client.get("/api/v1/pages", params={"job_id": str(job_id_a)}, headers=_HEADERS)

    items = response.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["job_id"] == str(job_id_a)


def test_list_filters_by_state(client: TestClient, engine: Engine) -> None:
    job_id, host = _seed_job_and_domain(engine)
    _seed_page(engine, job_id, host, state=PageState.ACTIVE)
    _seed_page(engine, job_id, host, state=PageState.FAILED)

    response = client.get("/api/v1/pages", params={"state": "active"}, headers=_HEADERS)

    items = response.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["state"] == "active"


def test_list_filters_by_changed_since(client: TestClient, engine: Engine) -> None:
    job_id, host = _seed_job_and_domain(engine)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    recent = datetime.now(UTC)
    _seed_page(engine, job_id, host, last_changed_at=old)
    recent_id = _seed_page(engine, job_id, host, last_changed_at=recent)

    cutoff = recent - timedelta(hours=1)
    response = client.get(
        "/api/v1/pages", params={"changed_since": cutoff.isoformat()}, headers=_HEADERS
    )

    items = response.json()["data"]["items"]
    assert [item["id"] for item in items] == [str(recent_id)]


def test_cursor_pagination_is_stable_with_concurrent_inserts(
    client: TestClient, engine: Engine
) -> None:
    job_id, host = _seed_job_and_domain(engine)
    original_ids = {str(_seed_page(engine, job_id, host)) for _ in range(5)}

    first = client.get(
        "/api/v1/pages", params={"job_id": str(job_id), "limit": 3}, headers=_HEADERS
    ).json()["data"]
    assert len(first["items"]) == 3
    cursor = first["next_cursor"]
    assert cursor is not None

    _seed_page(engine, job_id, host)  # concurrent insert between the two page fetches

    second = client.get(
        "/api/v1/pages",
        params={"job_id": str(job_id), "limit": 10, "cursor": cursor},
        headers=_HEADERS,
    ).json()["data"]

    all_ids = [item["id"] for item in first["items"]] + [item["id"] for item in second["items"]]
    assert original_ids <= set(all_ids)  # nothing from before the insert was lost
    assert len(all_ids) == len(set(all_ids))  # and nothing was duplicated


def test_get_unknown_page_is_404(client: TestClient) -> None:
    response = client.get(f"/api/v1/pages/{uuid.uuid4()}", headers=_HEADERS)

    assert response.status_code == 404


def test_get_page_returns_current_version_without_raw_html_by_default(
    client: TestClient, engine: Engine
) -> None:
    job_id, host = _seed_job_and_domain(engine)
    page_id = _seed_page_with_versions(engine, job_id, host, count=2)

    response = client.get(f"/api/v1/pages/{page_id}", headers=_HEADERS)

    data = response.json()["data"]
    assert data["current_version"]["version_no"] == 2
    assert data["raw_html"] is None


def test_get_page_includes_raw_html_when_flag_set(client: TestClient, engine: Engine) -> None:
    job_id, host = _seed_job_and_domain(engine)
    page_id = _seed_page_with_versions(engine, job_id, host, count=1)

    response = client.get(
        f"/api/v1/pages/{page_id}", params={"include_raw_html": True}, headers=_HEADERS
    )

    assert response.json()["data"]["raw_html"] == "<html>v1</html>"


def test_list_versions_ordered_by_version_no(client: TestClient, engine: Engine) -> None:
    job_id, host = _seed_job_and_domain(engine)
    page_id = _seed_page_with_versions(engine, job_id, host, count=3)

    response = client.get(f"/api/v1/pages/{page_id}/versions", headers=_HEADERS)

    versions = response.json()["data"]
    assert [v["version_no"] for v in versions] == [1, 2, 3]


def test_get_specific_version(client: TestClient, engine: Engine) -> None:
    job_id, host = _seed_job_and_domain(engine)
    page_id = _seed_page_with_versions(engine, job_id, host, count=2)

    response = client.get(f"/api/v1/pages/{page_id}/versions/1", headers=_HEADERS)

    data = response.json()["data"]
    assert data["version_no"] == 1
    assert data["clean_text"] == "version 1 text"


def test_get_unknown_version_is_404(client: TestClient, engine: Engine) -> None:
    job_id, host = _seed_job_and_domain(engine)
    page_id = _seed_page_with_versions(engine, job_id, host, count=1)

    response = client.get(f"/api/v1/pages/{page_id}/versions/99", headers=_HEADERS)

    assert response.status_code == 404


def test_list_requires_api_key_by_default(client: TestClient) -> None:
    response = client.get("/api/v1/pages")

    assert response.status_code == 401
