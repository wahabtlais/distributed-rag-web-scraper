"""Integration tests for ragcrawl.tasks.beat.recrawl_planner
(IMPLEMENTATION_PLAN.md Task 4.6).

Calls ``recrawl_planner()`` directly (not via Celery dispatch) and
patches ``app.send_task`` to record what it would have enqueued — safe
here specifically because nothing in these tests dispatches a *real*
Celery task through the same ``app`` (which would otherwise collide with
this patch, as Task 2.10's own tests found the hard way).
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.engine import Engine

import ragcrawl.tasks.beat as beat_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import CrawlJobStatus, PageState
from ragcrawl.core.models import CrawlJob, Domain, Page
from ragcrawl.tasks.beat import recrawl_planner

pytestmark = pytest.mark.integration


def _seed_page(
    engine: Engine,
    *,
    job_status: CrawlJobStatus = CrawlJobStatus.RUNNING,
    next_crawl_at: datetime | None,
) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    url = f"https://{host}/page"
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="recrawl test", seed_urls=[url], status=job_status))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash="deadbeef",
                state=PageState.ACTIVE,
                next_crawl_at=next_crawl_at,
            )
        )
        session.commit()
    return page_id


def _patch_send_task(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict, int | None]]:
    sent: list[tuple[str, dict, int | None]] = []
    monkeypatch.setattr(
        beat_module.app,
        "send_task",
        lambda name, kwargs, priority=None: sent.append((name, kwargs, priority)),
    )
    return sent


def test_due_pages_are_enqueued_and_not_due_pages_are_not(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _patch_send_task(monkeypatch)
    now = datetime.now(UTC)
    due_id = _seed_page(engine, next_crawl_at=now - timedelta(hours=1))
    not_due_id = _seed_page(engine, next_crawl_at=now + timedelta(hours=1))
    never_scheduled_id = _seed_page(engine, next_crawl_at=None)

    recrawl_planner()

    dispatched = {kwargs["page_id"] for _, kwargs, _ in sent}
    assert str(due_id) in dispatched
    assert str(not_due_id) not in dispatched
    assert str(never_scheduled_id) not in dispatched


def test_paused_and_cancelled_jobs_are_skipped(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _patch_send_task(monkeypatch)
    due = datetime.now(UTC) - timedelta(hours=1)
    paused_id = _seed_page(engine, job_status=CrawlJobStatus.PAUSED, next_crawl_at=due)
    cancelled_id = _seed_page(engine, job_status=CrawlJobStatus.CANCELLED, next_crawl_at=due)

    recrawl_planner()

    dispatched = {kwargs["page_id"] for _, kwargs, _ in sent}
    assert str(paused_id) not in dispatched
    assert str(cancelled_id) not in dispatched


def test_recrawls_are_dispatched_at_the_lowest_priority(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _patch_send_task(monkeypatch)
    _seed_page(engine, next_crawl_at=datetime.now(UTC) - timedelta(hours=1))

    recrawl_planner()

    assert sent
    assert all(priority == 1 for _, _, priority in sent)


def test_budget_is_respected(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(beat_module, "_RECRAWL_BUDGET_PER_SWEEP", 2)
    sent = _patch_send_task(monkeypatch)
    due = datetime.now(UTC) - timedelta(hours=1)
    for _ in range(5):
        _seed_page(engine, next_crawl_at=due)

    recrawl_planner()

    assert len(sent) == 2
