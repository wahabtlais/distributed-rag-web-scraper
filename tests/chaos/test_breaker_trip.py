"""Chaos test: target returns 429 then 403 — breaker trips, then recovers
(IMPLEMENTATION_PLAN.md Task 9.4, ARCHITECTURE.md §11.8).

The HTTP layer is monkeypatched (``ragcrawl.tasks.fetch.http_fetch`` —
the same pattern already used by ``tests/integration/tasks/test_fetch.py``
for deterministic status codes without real network flakiness), but
``ragcrawl.frontier.breaker`` is the real module against real Redis, not a
fake — this proves the actual wiring between ``classify()``,
``_handle_error()``'s ``breaker.record_failure()`` call, and
``_check_gates()``'s ``breaker.check()`` short-circuit, which
``tests/unit/frontier/test_breaker.py``'s fake-Redis tests (correctly)
never exercise. The 15-minute real cooldown
(``breaker._INITIAL_COOLDOWN_SECONDS``) is fast-forwarded by rewriting the
breaker's own Redis hash directly — the same store the system itself
reads, not a mock standing in for it — rather than actually sleeping 15
minutes.
"""

import time
import uuid

import httpx
import pytest
import redis as redis_lib
from sqlalchemy.engine import Engine

import ragcrawl.frontier.breaker as breaker_module
import ragcrawl.tasks.fetch as fetch_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, Domain, Page
from ragcrawl.fetcher.http import FetchResult
from ragcrawl.tasks.app import app
from ragcrawl.tasks.fetch import fetch_page

pytestmark = pytest.mark.chaos

app.conf.task_routes["ragcrawl.tasks.fetch.fetch_page"] = {"queue": "q.fetch"}
app.conf.task_routes["ragcrawl.tasks.process.process_page"] = {"queue": "q.process"}


def _fetch_result(host: str, status_code: int) -> FetchResult:
    return FetchResult(
        status_code=status_code,
        final_url=f"https://{host}/page",
        headers=httpx.Headers({"content-type": "text/html"}),
        body=b"blocked" if status_code >= 400 else b"<html><body>ok</body></html>",
        etag=None,
        last_modified=None,
        elapsed_seconds=0.01,
    )


def _force_cooldown_elapsed(host: str) -> None:
    """Rewrites the breaker's own Redis hash so its cooldown reads as
    already elapsed — fast-forwarding real time in the real store, not
    replacing the breaker's logic with a fake."""
    redis_client = redis_lib.Redis.from_url("redis://127.0.0.1:6379/0")
    try:
        redis_client.hset(f"breaker:{host}", "opened_at", 0)
    finally:
        redis_client.close()


def test_target_returns_429_then_403_trips_breaker_then_recovers(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    url = f"https://{host}/page"
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(Domain(host=host, max_rps=50.0, max_concurrency=10))
        session.add(CrawlJob(id=job_id, name="chaos breaker trip", seed_urls=[url]))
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
                state=PageState.QUEUED,
            )
        )
        session.commit()

    # --- Throttled (429) failures 1-4: seeded directly via the same
    # breaker.record_failure() call _handle_error() itself makes on a real
    # 429/403 — real exponential backoff between 5 real Celery retries
    # would add real wall-clock wait per attempt for no extra confidence
    # once the wiring for one real failure is proven below. -------------
    for _ in range(4):
        breaker_module.record_failure(host)
    assert breaker_module.check(host).allowed, "should not trip before the 5th failure"

    # --- Blocked (403), failure 5: a real fetch_page dispatch drives this
    # one — proving the real classify() -> _handle_error() ->
    # breaker.record_failure() wiring is what actually trips it, not just
    # this test calling record_failure() itself. ------------------------
    monkeypatch.setattr(fetch_module, "http_fetch", lambda *a, **k: _fetch_result(host, 403))
    fetch_page.apply_async(kwargs={"page_id": str(page_id), "url": url, "job_id": str(job_id)})

    deadline = time.monotonic() + 15.0
    tripped = False
    while time.monotonic() < deadline:
        if not breaker_module.check(host).allowed:
            tripped = True
            break
        time.sleep(0.3)
    assert tripped, "breaker never tripped after the 5th (real) 403 response"

    # --- Recovery: fast-forward the cooldown, then a real fetch_page ------
    # dispatch is the actual half-open probe — checking breaker.check()
    # directly here (rather than through the real task) would itself
    # consume the one allowed probe before the task ever got to it.
    monkeypatch.setattr(fetch_module, "http_fetch", lambda *a, **k: _fetch_result(host, 200))
    _force_cooldown_elapsed(host)
    fetch_page.apply_async(kwargs={"page_id": str(page_id), "url": url, "job_id": str(job_id)})

    deadline = time.monotonic() + 15.0
    recovered = False
    while time.monotonic() < deadline:
        with session_factory() as session:
            page = session.get(Page, page_id)
            if page is not None and page.state == PageState.ACTIVE:
                recovered = True
                break
        time.sleep(0.3)
    assert recovered, "the recovery probe never succeeded once the cooldown elapsed"
    assert breaker_module.check(host).allowed is True, (
        "breaker did not close after a successful probe"
    )
