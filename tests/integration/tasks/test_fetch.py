"""Integration tests for ragcrawl.tasks.fetch (IMPLEMENTATION_PLAN.md Task 2.10).

A real Celery worker thread executes fetch_page against real Postgres and
Redis; the HTTP layer itself is monkeypatched
(``ragcrawl.tasks.fetch.http_fetch``) so these tests are deterministic and
need no real network — Task 2.7 already covers ragcrawl.fetcher.http's own
correctness. Each test uses a unique host, since breaker/rate-limit state
lives in Redis and persists across tests in the same session.
"""

import time
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

import ragcrawl.tasks.fetch as fetch_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import CrawlJobStatus, PageState, RenderPolicy
from ragcrawl.core.exceptions import PermanentClientError
from ragcrawl.core.models import CrawlJob, DeadLetter, Domain, Page
from ragcrawl.fetcher.http import FetchResult
from ragcrawl.tasks.app import app
from ragcrawl.tasks.fetch import fetch_page

pytestmark = pytest.mark.integration

# Registered at import time, not per-test — app.amqp.router is a
# cached_property computed on the first dispatch anywhere in the process
# (see docs/DECISIONS.md and tests/integration/tasks/test_dlq.py for the
# full writeup). process_page/render_page don't exist yet (Phase 3 /
# Task 2.13); routing them just means a dispatched message sits
# unconsumed in its queue rather than erroring.
app.conf.task_routes["ragcrawl.tasks.fetch.fetch_page"] = {"queue": "q.fetch"}
app.conf.task_routes["ragcrawl.tasks.process.process_page"] = {"queue": "q.process"}
app.conf.task_routes["ragcrawl.tasks.render.render_page"] = {"queue": "q.render"}

_ORDINARY_HTML = (
    "<html><body><p>" + "a real sentence full of content. " * 40 + "</p></body></html>"
).encode()


def _fetch_result(
    host: str, status_code: int, body: bytes = _ORDINARY_HTML, headers: dict | None = None
) -> FetchResult:
    return FetchResult(
        status_code=status_code,
        final_url=f"https://{host}/page",
        headers=httpx.Headers(headers or {"content-type": "text/html"}),
        body=body,
        etag=None,
        last_modified=None,
        elapsed_seconds=0.01,
    )


def _unique_host() -> str:
    return f"example-{uuid.uuid4().hex[:8]}.test"


def _seed_job_and_page(engine: Engine, job_id: uuid.UUID, host: str) -> uuid.UUID:
    url = f"https://{host}/page"
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="fetch test", seed_urls=[url]))
        session.add(Domain(host=host))
        session.commit()
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash="deadbeef",
                state=PageState.DISCOVERED,
            )
        )
        session.commit()
    return page_id


def _wait_for_dead_letter(session_factory, job_id: uuid.UUID, timeout: float = 5.0) -> DeadLetter:
    """Polls rather than trusting AsyncResult.get() to have already
    observed on_failure()'s write — see tests/integration/tasks/test_dlq.py
    for the confirmed mark_as_failure-before-on_failure race this guards
    against."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            dead_letter = session.execute(
                select(DeadLetter).where(DeadLetter.job_id == job_id)
            ).scalar_one_or_none()
        if dead_letter is not None:
            return dead_letter
        time.sleep(0.1)
    raise AssertionError(f"no dead_letters row for job_id={job_id} within {timeout}s")


def test_happy_path_persists_page_and_routes_to_process(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _unique_host()
    monkeypatch.setattr(fetch_module, "http_fetch", lambda *a, **k: _fetch_result(host, 200))
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        fetch_module, "_enqueue_next_stage", lambda name, kwargs: sent.append((name, kwargs))
    )
    job_id = uuid.uuid4()
    page_id = _seed_job_and_page(engine, job_id, host)

    result = fetch_page.apply_async(
        kwargs={"page_id": str(page_id), "url": f"https://{host}/page", "job_id": str(job_id)}
    )
    result.get(timeout=10)

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.state == PageState.ACTIVE
        assert page.http_status == 200
        job = session.get(CrawlJob, job_id)
        assert job.fetched == 1

    assert len(sent) == 1
    name, kwargs = sent[0]
    assert name == "ragcrawl.tasks.process.process_page"
    assert kwargs["raw_hash"]
    assert kwargs["page_id"] == str(page_id)


def test_job_render_policy_always_forces_a_render_pass(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _ORDINARY_HTML has plenty of visible text and no SPA-shell markers —
    # the heuristic alone (ragcrawl.fetcher.escalation) would never
    # escalate it. Only crawl_jobs.render_policy=ALWAYS should force this.
    host = _unique_host()
    monkeypatch.setattr(fetch_module, "http_fetch", lambda *a, **k: _fetch_result(host, 200))
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        fetch_module, "_enqueue_next_stage", lambda name, kwargs: sent.append((name, kwargs))
    )
    job_id = uuid.uuid4()
    url = f"https://{host}/page"
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(
            CrawlJob(
                id=job_id,
                name="render policy test",
                seed_urls=[url],
                render_policy=RenderPolicy.ALWAYS,
            )
        )
        session.add(Domain(host=host))
        session.commit()
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash="deadbeef",
                state=PageState.DISCOVERED,
            )
        )
        session.commit()

    result = fetch_page.apply_async(
        kwargs={"page_id": str(page_id), "url": url, "job_id": str(job_id)}
    )
    result.get(timeout=10)

    assert len(sent) == 1
    name, _ = sent[0]
    assert name == "ragcrawl.tasks.render.render_page"


def test_not_modified_updates_page_and_terminates(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _unique_host()
    monkeypatch.setattr(
        fetch_module, "http_fetch", lambda *a, **k: _fetch_result(host, 304, body=b"")
    )
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        fetch_module, "_enqueue_next_stage", lambda name, kwargs: sent.append((name, kwargs))
    )
    job_id = uuid.uuid4()
    page_id = _seed_job_and_page(engine, job_id, host)

    result = fetch_page.apply_async(
        kwargs={"page_id": str(page_id), "url": f"https://{host}/page", "job_id": str(job_id)}
    )
    result.get(timeout=10)

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.state == PageState.UNCHANGED
        assert page.next_crawl_at is not None
        job = session.get(CrawlJob, job_id)
        assert job.fetched == 1
        assert job.unchanged == 1

    assert sent == []  # 304 terminates — nothing routed onward


def test_permanent_failure_dead_letters_without_retrying(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _unique_host()
    monkeypatch.setattr(
        fetch_module, "http_fetch", lambda *a, **k: _fetch_result(host, 404, body=b"not found")
    )
    job_id = uuid.uuid4()
    page_id = _seed_job_and_page(engine, job_id, host)

    result = fetch_page.apply_async(
        kwargs={"page_id": str(page_id), "url": f"https://{host}/page", "job_id": str(job_id)}
    )
    with pytest.raises(PermanentClientError):
        result.get(timeout=10)

    session_factory = build_session_factory(engine)
    dead_letter = _wait_for_dead_letter(session_factory, job_id)
    assert dead_letter.task_name == "ragcrawl.tasks.fetch.fetch_page"

    with session_factory() as session:
        job = session.get(CrawlJob, job_id)
        assert job.failed == 1
        page = session.get(Page, page_id)
        assert page.state == PageState.FAILED


@pytest.mark.parametrize("status", [CrawlJobStatus.PAUSED, CrawlJobStatus.CANCELLED])
def test_paused_or_cancelled_job_drops_the_task_without_fetching(
    engine: Engine,
    celery_session_worker,
    monkeypatch: pytest.MonkeyPatch,
    status: CrawlJobStatus,
) -> None:
    """Task 2.15: 'workers check it and drop tasks for paused/cancelled
    jobs' — the API only ever flips crawl_jobs.status; this is the other
    half of that contract."""
    host = _unique_host()
    fetch_calls: list[str] = []
    monkeypatch.setattr(
        fetch_module,
        "http_fetch",
        lambda *a, **k: fetch_calls.append(host) or _fetch_result(host, 200),
    )
    job_id = uuid.uuid4()
    page_id = _seed_job_and_page(engine, job_id, host)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.get(CrawlJob, job_id).status = status
        session.commit()

    result = fetch_page.apply_async(
        kwargs={"page_id": str(page_id), "url": f"https://{host}/page", "job_id": str(job_id)}
    )
    result.get(timeout=10)

    assert fetch_calls == []
    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.state == PageState.DISCOVERED  # untouched — the task dropped before fetching
