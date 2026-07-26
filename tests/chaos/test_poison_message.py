"""Chaos test: poison message — capped at its error class's configured
retry budget, dead-lettered, never loops forever (IMPLEMENTATION_PLAN.md
Task 9.4, ARCHITECTURE.md §11.7/§16.2).

A real Celery worker thread executes ``fetch_page`` against real Postgres
and Redis; the HTTP layer is monkeypatched to *always* return 503 (a
target that can never succeed — the "poison message" scenario) so the
test is deterministic. What's under test is the whole failure-handling
chain: ``classify()`` -> ``RetryPolicy.max_attempts`` -> Celery's own
retry loop -> ``DeadLetterTask.on_failure`` -> a `dead_letters` row with
exactly the attempt count the policy allows, and confirmation that no
further attempt is ever scheduled past it.
"""

import time
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

import ragcrawl.tasks.fetch as fetch_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import DeadLetterStatus, ErrorType
from ragcrawl.core.exceptions import ServerTransientError
from ragcrawl.core.models import CrawlJob, DeadLetter, Domain, Page
from ragcrawl.fetcher.classify import retry_policy
from ragcrawl.fetcher.http import FetchResult
from ragcrawl.tasks.app import app
from ragcrawl.tasks.fetch import fetch_page

pytestmark = pytest.mark.chaos

app.conf.task_routes["ragcrawl.tasks.fetch.fetch_page"] = {"queue": "q.fetch"}

_ALWAYS_503 = FetchResult(
    status_code=503,
    final_url="https://poison.test/page",
    headers=httpx.Headers({"content-type": "text/html"}),
    body=b"service unavailable",
    etag=None,
    last_modified=None,
    elapsed_seconds=0.01,
)


def _wait_for_dead_letter(session_factory, job_id: uuid.UUID, timeout: float) -> DeadLetter:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            dead_letter = session.execute(
                select(DeadLetter).where(DeadLetter.job_id == job_id)
            ).scalar_one_or_none()
        if dead_letter is not None:
            return dead_letter
        time.sleep(0.2)
    raise AssertionError(f"no dead_letters row for job_id={job_id} within {timeout}s")


def test_poison_message_is_capped_dead_lettered_and_never_loops(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = f"poison-{uuid.uuid4().hex[:8]}.test"
    url = f"https://{host}/page"
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()

    monkeypatch.setattr(fetch_module, "http_fetch", lambda *a, **k: _ALWAYS_503)

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(Domain(host=host, max_rps=50.0, max_concurrency=10))
        session.add(CrawlJob(id=job_id, name="chaos poison message", seed_urls=[url]))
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
            )
        )
        session.commit()

    fetch_page.apply_async(kwargs={"page_id": str(page_id), "url": url, "job_id": str(job_id)})

    dead_letter = _wait_for_dead_letter(session_factory, job_id, timeout=60.0)

    expected_attempts = retry_policy(ServerTransientError).max_attempts + 1
    assert dead_letter.error_type == ErrorType.SERVER_TRANSIENT
    assert dead_letter.status == DeadLetterStatus.OPEN
    assert dead_letter.attempts == expected_attempts, (
        f"expected exactly {expected_attempts} attempts (initial + "
        f"{retry_policy(ServerTransientError).max_attempts} retries), got {dead_letter.attempts}"
    )

    # --- Never loops: no further attempt is scheduled past the cap -------
    # If the task were still retrying, either the page's consecutive-
    # failure counter would keep climbing or a later dead-letter row would
    # appear; waiting past the point where a 6th attempt *would* have fired
    # (per the policy's own backoff formula, well under this window) and
    # confirming there is still exactly one dead_letters row proves it
    # actually stopped rather than merely "hasn't retried yet."
    time.sleep(5.0)
    with session_factory() as session:
        dead_letter_count = session.execute(
            select(DeadLetter).where(DeadLetter.job_id == job_id)
        ).scalars()
        assert len(list(dead_letter_count)) == 1
