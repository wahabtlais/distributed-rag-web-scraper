"""Integration tests for /api/v1/stats (IMPLEMENTATION_PLAN.md Task 7.6).

``ragcrawl.tasks.beat.stats_rollup`` is called directly (a plain function
call, not through Celery — the established pattern in this codebase for
exercising a task's real logic without broker/worker machinery) to
materialize real data into ``stats_rollup`` before asserting on the
endpoint that reads it.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import ChunkContentType, PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion, StatsRollup
from ragcrawl.tasks.beat import stats_rollup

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


def _seed_recent_activity(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    version_id = uuid.uuid4()
    # stats_rollup() only summarizes the just-*completed* previous minute
    # (never the still-in-progress current one). The middle of that window
    # lands correctly regardless of exactly when within the current minute
    # this test happens to run — a fixed "N seconds ago" offset wouldn't,
    # since the window's boundary is wall-clock-aligned, not relative.
    bucket_end = datetime.now(UTC).replace(second=0, microsecond=0)
    now = bucket_end - timedelta(seconds=30)

    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="stats test", seed_urls=["https://x/page"]))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=f"https://{host}/page",
                canonical_url=f"https://{host}/page",
                url_hash="deadbeef",
                state=PageState.ACTIVE,
                last_crawled_at=now,
                fetch_latency_ms=250,
            )
        )
        session.commit()
    with session_factory() as session:
        session.add(
            PageVersion(
                id=version_id,
                page_id=page_id,
                version_no=1,
                raw_hash="r",
                clean_hash="c",
                clean_text="text",
                is_active=True,
                fetched_at=now,
            )
        )
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version_id
        session.commit()
    with session_factory() as session:
        session.add(
            Chunk(
                id=uuid.uuid4(),
                page_version_id=version_id,
                page_id=page_id,
                chunk_index=0,
                chunk_hash=uuid.uuid4().hex,
                content_type=ChunkContentType.PROSE,
                text="text",
                token_count=1,
                embedding=[0.0] * 384,
                created_at=now,
            )
        )
        session.commit()


def test_stats_reflects_the_materialized_rollup(client: TestClient, engine: Engine) -> None:
    _seed_recent_activity(engine)
    stats_rollup()

    response = client.get("/api/v1/stats", headers=_HEADERS)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["versions_created_last_hour"] >= 1
    assert data["chunks_indexed_last_hour"] >= 1
    assert data["pages_per_minute"] >= 0
    assert isinstance(data["error_rate"], float)
    assert isinstance(data["dlq_depth"], int)
    assert isinstance(data["workers_by_role"], dict)
    assert isinstance(data["queue_depths"], dict)
    assert set(data["queue_depths"]) == {"q.fetch", "q.render", "q.process", "q.embed", "q.dlq"}


def test_stats_rollup_is_idempotent_for_the_same_minute(engine: Engine) -> None:
    _seed_recent_activity(engine)

    stats_rollup()
    stats_rollup()  # re-run must upsert, not duplicate the row

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        bucket = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
        rows = list(
            session.execute(
                select(StatsRollup).where(StatsRollup.minute_bucket == bucket)
            ).scalars()
        )
    assert len(rows) == 1


def test_stats_requires_api_key(client: TestClient) -> None:
    response = client.get("/api/v1/stats")

    assert response.status_code == 401
