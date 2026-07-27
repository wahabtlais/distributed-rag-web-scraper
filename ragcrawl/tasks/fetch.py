"""``fetch_page`` — admit, fetch, classify, retry/dead-letter, route
(IMPLEMENTATION_PLAN.md Task 2.10, ARCHITECTURE.md §9.3, §10.3, §11.4).
Also ``admit_seed_urls`` — the async admission hand-off ``POST /crawl``
(Task 2.15) dispatches to, so the endpoint itself never does I/O.

The task body itself is deliberately thin (Rule 8, ≤15 lines): every
branch delegates to a helper, so the orchestration — the actual sequence
of decisions — reads as one flat list rather than being buried in
nested try/except.

Design note (docs/DECISIONS.md has the full writeup): ``fetch_page`` does
*not* call ``frontier.admission.admit()`` — that's ``admit_and_enqueue``'s
job, called once when a ``Page`` row is first created (by
``admit_seed_urls`` for seeds, later by Phase 3's link discovery for
everything else). Calling ``admit()`` again inside ``fetch_page`` would
re-run ``dedupe.mark_seen()`` against an already-admitted URL and
incorrectly report every fetch as a duplicate. What *does* need
re-checking on every attempt — because they change from moment to moment,
unlike dedupe/robots — are the breaker and the rate-limit token bucket, so
``fetch_page`` calls those two directly.
"""

import uuid
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import AdmissionOutcome, CrawlJobStatus, PageState, RenderPolicy
from ragcrawl.core.exceptions import (
    BlockedError,
    RagCrawlError,
    ThrottledError,
    TransientNetworkError,
)
from ragcrawl.core.hashing import raw_hash as compute_raw_hash
from ragcrawl.core.logging import bind_trace
from ragcrawl.core.models import CrawlJob, Domain, Page, PageVersion
from ragcrawl.fetcher.classify import RetryPolicy, classify, compute_backoff, retry_policy
from ragcrawl.fetcher.escalation import should_render
from ragcrawl.fetcher.http import FetchResult
from ragcrawl.fetcher.http import fetch as http_fetch
from ragcrawl.fetcher.recipes import match_recipe
from ragcrawl.frontier import breaker, politeness
from ragcrawl.frontier.admission import AdmissionResult, admit, increment_counter
from ragcrawl.tasks.app import app
from ragcrawl.tasks.dlq import DeadLetterTask
from ragcrawl.versioning.change import ChangeDecision, check_raw_hash
from ragcrawl.versioning.scheduling import compute_next_recrawl


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


# The three failure classes ARCHITECTURE.md §11.8 calls "hard failures"
# (403/429/timeout) — the ones that plausibly mean *this host* is actively
# blocking the crawler, as opposed to a one-off network hiccup or a
# permanent 404 that says nothing about the host's disposition.
_BREAKER_TRIP_CLASSES = (BlockedError, ThrottledError, TransientNetworkError)

# A domain that's merely rate-limited or breaker-open isn't the *page's*
# fault — it should be retried until the domain recovers, not exhausted
# into a dead letter after a handful of attempts. Large-but-bounded, so a
# domain that never recovers still terminates eventually.
_GATE_MAX_RETRIES = 1000


class FetchTask(DeadLetterTask):
    """DeadLetterTask plus fetch-specific bookkeeping on terminal failure.

    ``on_failure`` only fires once Celery has genuinely given up on a
    task (exhausted retries, or a non-retryable exception) — never on an
    individual retry — so the page/job state updates here happen exactly
    once per terminally-failed page, matching ``failed``'s intended
    meaning as a ``crawl_jobs`` counter.
    """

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
    base=FetchTask,
    name="ragcrawl.tasks.fetch.fetch_page",
    max_retries=_GATE_MAX_RETRIES,
)
def fetch_page(
    self: FetchTask, page_id: str, url: str, job_id: str, trace_id: str | None = None
) -> None:
    bind_trace(trace_id)
    if _job_should_halt(job_id):
        return
    page = _load_page(page_id)
    wait = _check_gates(page.domain_id)
    if wait is not None:
        raise self.retry(countdown=wait)
    result = _attempt_fetch(self, page, url)
    if result is None:
        return  # error already handled (retried, or dead-lettered) below
    if result.status_code == 304:
        _handle_not_modified(page, job_id)
    else:
        _handle_success(page, job_id, result)


def _load_page(page_id: str) -> Page:
    with _session_factory()() as session:
        page = session.get(Page, uuid.UUID(page_id))
    if page is None:
        raise ValueError(f"no page with id {page_id}")
    return page


def _check_gates(host: str) -> float | None:
    """Breaker + rate-limit checks, re-run at actual fetch time. Returns
    seconds to wait if blocked, else None."""
    breaker_result = breaker.check(host)
    if not breaker_result.allowed:
        return breaker_result.retry_after if breaker_result.retry_after is not None else 60.0
    acquire_result = politeness.try_acquire(host)
    if not acquire_result.granted:
        return acquire_result.wait_seconds
    return None


_HALTED_JOB_STATUSES = (CrawlJobStatus.PAUSED, CrawlJobStatus.CANCELLED)


def _job_should_halt(job_id: str) -> bool:
    """Task 2.15: paused/cancelled jobs drain rather than stop instantly —
    every already-queued task checks this and drops itself instead of
    fetching, rather than the API trying to purge in-flight broker
    messages synchronously."""
    with _session_factory()() as session:
        job = session.get(CrawlJob, uuid.UUID(job_id))
    return job is not None and job.status in _HALTED_JOB_STATUSES


@app.task(name="ragcrawl.tasks.fetch.admit_seed_urls")  # type: ignore[untyped-decorator]
def admit_seed_urls(job_id: str, seed_urls: list[str]) -> None:
    """Admits and enqueues a crawl job's seed URLs.

    Dispatched once, fire-and-forget, by ``POST /crawl`` — admission does
    real I/O (robots.txt fetches, Redis dedupe/breaker/rate-limit checks)
    that would blow the endpoint's <200ms budget if done inline, so the
    request handler only ever creates the ``crawl_jobs`` row and hands the
    seed list off here.
    """
    for url in seed_urls:
        result = admit_and_enqueue(job_id, url, depth=0, discovered_from_page_id=None)
        retry_admission_if_gated(job_id, url, result, depth=0, discovered_from_page_id=None)


def retry_admission_if_gated(
    job_id: str,
    url: str,
    result: AdmissionResult,
    *,
    depth: int,
    discovered_from_page_id: str | None,
) -> None:
    """Schedules a retry for a RATE_LIMITED/BREAKER_OPEN admission outcome
    instead of letting the URL be silently and permanently dropped.

    A real bug found via Task 10.4's live benchmark: submitting many seed
    URLs (or, in normal crawling, many discovered links —
    ``ragcrawl.tasks.process._admit_and_enqueue_link`` calls this too) for
    the same domain faster than its rate-limit bucket refills used to lose
    every URL past the domain's burst capacity forever — never fetched,
    never marked failed, never dead-lettered (docs/DECISIONS.md, 2026-07-26).
    """
    if result.outcome in (AdmissionOutcome.RATE_LIMITED, AdmissionOutcome.BREAKER_OPEN):
        retry_admission.apply_async(
            args=[job_id, url],
            kwargs={"depth": depth, "discovered_from_page_id": discovered_from_page_id},
            countdown=result.retry_after if result.retry_after is not None else 1.0,
        )


@app.task(  # type: ignore[untyped-decorator]
    bind=True, name="ragcrawl.tasks.fetch.retry_admission", max_retries=_GATE_MAX_RETRIES
)
def retry_admission(
    self: Any, job_id: str, url: str, *, depth: int, discovered_from_page_id: str | None
) -> None:
    """Re-attempts admission for a URL previously denied for a retryable
    reason. ``count_discovered=False`` — the original attempt already
    incremented ``crawl_jobs.discovered`` once for this URL; retrying
    admission must not count it again.

    Checks ``_job_should_halt`` first, unlike a first admission attempt —
    a job whose link discovery vastly outpaces its target domain's rate
    limit (a real gap found live: a single crawl discovered 10,000+ URLs
    against a domain rate-limited to ~1/sec) can leave thousands of these
    queued; without this check, cancelling/pausing the job would not stop
    them from continuing to retry each other for up to `_GATE_MAX_RETRIES`
    attempts apiece, keeping the shared `q.fetch` queue saturated and
    starving every other job's real fetches. See docs/DECISIONS.md.
    """
    if _job_should_halt(job_id):
        return
    result = admit_and_enqueue(
        job_id,
        url,
        depth=depth,
        discovered_from_page_id=discovered_from_page_id,
        count_discovered=False,
    )
    if result.outcome in (AdmissionOutcome.RATE_LIMITED, AdmissionOutcome.BREAKER_OPEN):
        raise self.retry(countdown=result.retry_after if result.retry_after is not None else 1.0)


def admit_and_enqueue(
    job_id: str,
    url: str,
    *,
    depth: int,
    discovered_from_page_id: str | None,
    count_discovered: bool = True,
) -> AdmissionResult:
    """The one place a URL is admitted and turned into a ``Page`` row —
    reused by seed admission now and by Phase 3's link discovery later,
    so there is exactly one implementation of "admit, then create, then
    enqueue" in the codebase.

    Tries admission exactly once and returns the outcome — never retries
    itself; callers that want a RATE_LIMITED/BREAKER_OPEN outcome retried
    call ``retry_admission_if_gated`` with the result. ``count_discovered``
    is False only when called from ``retry_admission``, so a retried URL
    isn't counted as freshly "discovered" a second time.
    """
    if count_discovered:
        increment_counter(uuid.UUID(job_id), "discovered")

    result = admit(url, uuid.UUID(job_id))
    if result.outcome is not AdmissionOutcome.ADMITTED:
        return result

    # ADMITTED guarantees both are set.
    assert result.canonical_url is not None
    assert result.url_hash is not None
    host = urlsplit(result.canonical_url).netloc
    _ensure_domain(host)

    page_id = uuid.uuid4()
    with _session_factory()() as session:
        session.add(
            Page(
                id=page_id,
                job_id=uuid.UUID(job_id),
                domain_id=host,
                url=url,
                canonical_url=result.canonical_url,
                url_hash=result.url_hash,
                depth=depth,
                discovered_from_page_id=(
                    uuid.UUID(discovered_from_page_id) if discovered_from_page_id else None
                ),
                state=PageState.QUEUED,
            )
        )
        # A newly-admitted URL means there's fresh work for this job — if
        # the completion sweeper (ragcrawl.tasks.beat.job_completion_sweeper)
        # already marked it COMPLETED before this later discovery arrived,
        # that label is now stale. Only COMPLETED -> RUNNING; never touches
        # a user's own PAUSED/CANCELLED.
        session.execute(
            update(CrawlJob)
            .where(CrawlJob.id == uuid.UUID(job_id), CrawlJob.status == CrawlJobStatus.COMPLETED)
            .values(status=CrawlJobStatus.RUNNING, finished_at=None)
        )
        session.commit()

    # ARCHITECTURE.md §9.1: seeds/user-initiated recrawls get priority 9;
    # discovered links get 5 — so a background recrawl sweep (priority 1,
    # Task 4.6) never starves an interactive crawl the user is watching.
    priority = 9 if discovered_from_page_id is None else 5
    _enqueue_next_stage(
        "ragcrawl.tasks.fetch.fetch_page",
        {"page_id": str(page_id), "url": result.canonical_url, "job_id": job_id},
        priority=priority,
    )
    return result


def _ensure_domain(host: str) -> None:
    with _session_factory()() as session:
        if session.get(Domain, host) is not None:
            return
        session.add(Domain(host=host))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()  # lost a race with another concurrent admission for this host


def _attempt_fetch(self: FetchTask, page: Page, url: str) -> FetchResult | None:
    try:
        result = http_fetch(url, etag=page.etag, last_modified=page.last_modified)
    except Exception as exc:
        _handle_error(self, page, exc)
        return None
    if result.status_code >= 400:
        _handle_error(self, page, result)
        return None
    return result


def _handle_error(self: FetchTask, page: Page, result_or_exc: FetchResult | Exception) -> None:
    """Classify the failure, trip the breaker if it signals an active
    block, and retry per the error class's policy — or let the classified
    error propagate to ``FetchTask.on_failure`` (dead-letter) once that
    policy's attempt budget is spent.
    """
    error_class = classify(result_or_exc)
    host = urlsplit(page.canonical_url).netloc
    if error_class in _BREAKER_TRIP_CLASSES:
        breaker.record_failure(host)

    policy = retry_policy(error_class)
    exc: RagCrawlError | Exception = (
        result_or_exc
        if isinstance(result_or_exc, Exception)
        else error_class(f"HTTP {result_or_exc.status_code}")
    )
    countdown = _retry_countdown(result_or_exc, policy, self.request.retries)
    _update_page(page.id, consecutive_failures=page.consecutive_failures + 1)
    raise self.retry(exc=exc, countdown=countdown, max_retries=policy.max_attempts)


def _retry_countdown(
    result_or_exc: FetchResult | Exception, policy: RetryPolicy, attempt: int
) -> float:
    if policy.honors_retry_after and isinstance(result_or_exc, FetchResult):
        retry_after = _parse_retry_after(result_or_exc.headers.get("retry-after"))
        if retry_after is not None:
            return retry_after
    return compute_backoff(policy, attempt)


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None  # HTTP-date form is not handled; falls back to computed backoff


def _current_raw_hash(page_id: uuid.UUID) -> str | None:
    with _session_factory()() as session:
        page = session.get(Page, page_id)
        if page is None or page.current_version_id is None:
            return None
        version = session.get(PageVersion, page.current_version_id)
        return version.raw_hash if version is not None else None


def _apply_recrawl_schedule(page_id: uuid.UUID, *, changed: bool) -> None:
    with _session_factory()() as session:
        page = session.get(Page, page_id)
        current_interval = page.crawl_interval_seconds if page is not None else None
    schedule = compute_next_recrawl(changed=changed, current_interval_seconds=current_interval)
    _update_page(
        page_id,
        next_crawl_at=schedule.next_crawl_at,
        crawl_interval_seconds=schedule.crawl_interval_seconds,
    )


def _handle_not_modified(page: Page, job_id: str) -> None:
    breaker.record_success(urlsplit(page.canonical_url).netloc)
    _update_page(
        page.id,
        last_crawled_at=datetime.now(UTC),
        consecutive_failures=0,
        state=PageState.UNCHANGED,
    )
    _apply_recrawl_schedule(page.id, changed=False)  # Tier 1 (HTTP 304)
    increment_counter(uuid.UUID(job_id), "fetched")
    increment_counter(uuid.UUID(job_id), "unchanged")


def _resolve_render_policy_override(page: Page) -> RenderPolicy:
    """Resolves the one non-recipe render-policy override ``should_render``
    consults, between the two separate, real controls that exist for it:
    ``domains.render_policy`` (a durable, operator-set knob via ``PATCH
    /domains/{host}``, Task 7.7) and ``crawl_jobs.render_policy`` (set once
    at crawl creation, Task 2.15). Domain wins when both are non-``auto``
    — it's the more deliberate, longer-lived decision; a one-off job
    setting shouldn't quietly override an operator who already configured
    this domain to always/never render.
    """
    with _session_factory()() as session:
        domain = session.get(Domain, page.domain_id)
        if domain is not None and domain.render_policy is not RenderPolicy.AUTO:
            return domain.render_policy
        job = session.get(CrawlJob, page.job_id)
        if job is not None:
            return job.render_policy
    return RenderPolicy.AUTO


def _handle_success(page: Page, job_id: str, result: FetchResult) -> None:
    now = datetime.now(UTC)
    host = urlsplit(page.canonical_url).netloc
    breaker.record_success(host)
    new_raw_hash = compute_raw_hash(result.body)

    is_html = (result.headers.get("content-type", "").split(";")[0].strip().lower()) in (
        "text/html",
        "application/xhtml+xml",
    )
    recipe = match_recipe(result.final_url) if is_html else None
    override = _resolve_render_policy_override(page)
    needs_render = is_html and should_render(result.final_url, result.body, recipe, override)

    # Tier 2 (raw_hash) only applies to the direct (non-render) path: a
    # render pass reads the post-JS DOM, not this raw HTTP body, so the
    # comparison that matters for an escalated page happens downstream
    # once render_page has its own raw_hash — not implemented for the
    # render path yet, a known, documented gap under this session's time
    # constraints (see docs/DECISIONS.md).
    decision = ChangeDecision.CHANGED
    if not needs_render:
        decision, _ = check_raw_hash(new_raw_hash, _current_raw_hash(page.id))

    _update_page(
        page.id,
        http_status=result.status_code,
        content_type=result.headers.get("content-type"),
        etag=result.etag,
        last_modified=result.last_modified,
        last_crawled_at=now,
        first_crawled_at=page.first_crawled_at or now,
        consecutive_failures=0,
        state=PageState.ACTIVE if decision == ChangeDecision.CHANGED else PageState.UNCHANGED,
        fetch_latency_ms=int(result.elapsed_seconds * 1000),
    )
    increment_counter(uuid.UUID(job_id), "fetched")

    if decision == ChangeDecision.UNCHANGED:
        _apply_recrawl_schedule(page.id, changed=False)
        increment_counter(uuid.UUID(job_id), "unchanged")
        return  # Tier 2: raw bytes identical — stop before spending time on extraction

    if needs_render:
        # render_page re-fetches url through Playwright itself (that's the
        # entire point of escalating) — it has no use for this fetch's raw
        # body, so it isn't sent.
        _enqueue_next_stage(
            "ragcrawl.tasks.render.render_page",
            {"page_id": str(page.id), "job_id": job_id, "url": result.final_url},
        )
        return

    _enqueue_next_stage(
        "ragcrawl.tasks.process.process_page",
        {
            "page_id": str(page.id),
            "job_id": job_id,
            "url": result.final_url,
            "raw_html": result.body.decode("utf-8", errors="replace"),
            "raw_hash": new_raw_hash,
        },
    )


def _enqueue_next_stage(
    task_name: str, kwargs: dict[str, object], priority: int | None = None
) -> None:
    """Thin wrapper around ``app.send_task``, kept separate so tests can
    intercept just this call — ``app.send_task`` is also what
    ``fetch_page.apply_async`` itself uses internally, so patching it
    directly would break dispatching fetch_page in the first place.
    """
    options: dict[str, object] = {"priority": priority} if priority is not None else {}
    app.send_task(task_name, kwargs=kwargs, **options)


def _update_page(page_id: uuid.UUID, **fields: object) -> None:
    with _session_factory()() as session:
        session.execute(update(Page).where(Page.id == page_id).values(**fields))
        session.commit()
