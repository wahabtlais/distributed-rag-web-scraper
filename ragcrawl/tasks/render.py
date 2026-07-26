"""``render_page`` — thin render orchestration on the dedicated ``q.render``
queue (IMPLEMENTATION_PLAN.md Task 2.13, ARCHITECTURE.md §10.5).

Consumes what ``fetch_page`` enqueues once escalation decides a page needs
a browser (``ragcrawl.fetcher.escalation``). Re-fetches the URL itself,
through Playwright this time — the raw HTTP body that led to escalation
was, by definition, not good enough to use.
"""

import hashlib
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import CrawlJobStatus, PageState
from ragcrawl.core.models import CrawlJob, Page
from ragcrawl.fetcher.recipes import match_recipe
from ragcrawl.fetcher.render import RenderResult, RenderTimeoutError
from ragcrawl.fetcher.render import render as render_content
from ragcrawl.frontier import breaker, politeness
from ragcrawl.frontier.admission import increment_counter
from ragcrawl.tasks.app import app
from ragcrawl.tasks.dlq import DeadLetterTask

# Same reasoning as ragcrawl.tasks.fetch: a rate-limited or breaker-open
# domain isn't this page's fault, so it retries until the domain recovers
# rather than being exhausted into a dead letter quickly.
_GATE_MAX_RETRIES = 1000


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


class RenderTask(DeadLetterTask):
    """DeadLetterTask plus the same fetch-specific bookkeeping FetchTask
    applies on terminal failure — a render that never succeeds is exactly
    as much a failed page as a fetch that never succeeds."""

    def on_failure(
        self,
        exc: BaseException,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        page_id = kwargs.get("page_id")
        job_id = kwargs.get("job_id")
        if page_id is not None:
            _update_page(uuid.UUID(page_id), state=PageState.FAILED)
        if job_id is not None:
            increment_counter(uuid.UUID(job_id), "failed")
        super().on_failure(exc, task_id, args, kwargs, einfo)


@app.task(  # type: ignore[untyped-decorator]
    bind=True,
    base=RenderTask,
    name="ragcrawl.tasks.render.render_page",
    max_retries=1,
    soft_time_limit=30,
    time_limit=45,
)
def render_page(self: RenderTask, page_id: str, job_id: str, url: str) -> None:
    if _job_should_halt(job_id):
        return
    wait = _check_gates(urlsplit(url).netloc)
    if wait is not None:
        raise self.retry(countdown=wait, max_retries=_GATE_MAX_RETRIES)
    recipe = match_recipe(url)
    try:
        result = render_content(url, recipe=recipe)
    except (RenderTimeoutError, SoftTimeLimitExceeded) as exc:
        raise self.retry(exc=exc, countdown=5) from exc
    _persist_and_route(page_id, job_id, result)


def _check_gates(host: str) -> float | None:
    """Same breaker + rate-limit re-check ``fetch_page`` does — a render
    still counts as a request to the domain and must obey the same
    politeness budget (ARCHITECTURE.md §11.3: rate limiting is global
    regardless of which mechanism performs the fetch)."""
    breaker_result = breaker.check(host)
    if not breaker_result.allowed:
        return breaker_result.retry_after if breaker_result.retry_after is not None else 60.0
    acquire_result = politeness.try_acquire(host)
    if not acquire_result.granted:
        return acquire_result.wait_seconds
    return None


_HALTED_JOB_STATUSES = (CrawlJobStatus.PAUSED, CrawlJobStatus.CANCELLED)


def _job_should_halt(job_id: str) -> bool:
    """Same drain semantics as ragcrawl.tasks.fetch — Task 2.15."""
    with _session_factory()() as session:
        job = session.get(CrawlJob, uuid.UUID(job_id))
    return job is not None and job.status in _HALTED_JOB_STATUSES


def _persist_and_route(page_id: str, job_id: str, result: RenderResult) -> None:
    now = datetime.now(UTC)
    raw_hash = hashlib.sha256(result.html.encode("utf-8")).hexdigest()
    _update_page(
        uuid.UUID(page_id),
        last_crawled_at=now,
        state=PageState.ACTIVE,
        consecutive_failures=0,
    )
    increment_counter(uuid.UUID(job_id), "fetched")
    # Same interim hand-off as fetch_page's process_page routing — see
    # docs/DECISIONS.md: page_versions rows don't exist until Phase 4.
    _enqueue_next_stage(
        "ragcrawl.tasks.process.process_page",
        {
            "page_id": page_id,
            "job_id": job_id,
            "url": result.final_url,
            "raw_html": result.html,
            "raw_hash": raw_hash,
        },
    )


def _enqueue_next_stage(task_name: str, kwargs: dict[str, object]) -> None:
    """Thin wrapper around ``app.send_task``, kept separate so tests can
    intercept just this call — ``app.send_task`` is also what
    ``render_page.apply_async`` itself uses internally, so patching it
    directly would break dispatching render_page in the first place."""
    app.send_task(task_name, kwargs=kwargs)


def _update_page(page_id: uuid.UUID, **fields: object) -> None:
    with _session_factory()() as session:
        session.execute(update(Page).where(Page.id == page_id).values(**fields))
        session.commit()
