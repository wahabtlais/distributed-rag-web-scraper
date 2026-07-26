"""Admission control (IMPLEMENTATION_PLAN.md Task 2.6, Rule 26).

The single place a URL passes through before any fetch is attempted:
canonicalize -> dedupe -> robots -> breaker -> token bucket, in that exact
order, short-circuiting on the first refusal. No code path in the
repository may fetch without calling admit() first.
"""

import uuid
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import AdmissionOutcome
from ragcrawl.core.models import CrawlJob
from ragcrawl.frontier import breaker, dedupe, politeness, robots
from ragcrawl.frontier.canonical import canonicalize, url_hash


@dataclass(frozen=True)
class AdmissionResult:
    outcome: AdmissionOutcome
    canonical_url: str | None = None
    url_hash: str | None = None
    retry_after: float | None = None


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


def admit(url: str, job_id: uuid.UUID, *, base: str | None = None) -> AdmissionResult:
    """Decide whether ``url`` may be fetched right now, for crawl job ``job_id``.

    Order is the whole point of this function: canonicalize -> dedupe ->
    robots -> breaker -> token bucket. Each check only runs if every
    earlier one passed — a robots-denied URL, for example, never reaches
    the breaker or consumes a rate-limit token.
    """
    try:
        canonical = canonicalize(url, base=base)
    except ValueError:
        return AdmissionResult(outcome=AdmissionOutcome.INVALID_URL)

    hash_ = url_hash(canonical)
    host = urlsplit(canonical).netloc

    if not dedupe.mark_seen(str(job_id), hash_):
        return AdmissionResult(
            outcome=AdmissionOutcome.DUPLICATE, canonical_url=canonical, url_hash=hash_
        )

    if not robots.is_allowed(canonical, get_settings().user_agent):
        increment_counter(job_id, "skipped_robots")
        return AdmissionResult(
            outcome=AdmissionOutcome.ROBOTS_DENIED, canonical_url=canonical, url_hash=hash_
        )

    breaker_result = breaker.check(host)
    if not breaker_result.allowed:
        # Retryable, unlike DUPLICATE/ROBOTS_DENIED/INVALID_URL — unmark so
        # a later retry of this same URL passes dedupe fresh instead of
        # being rejected as a duplicate of its own earlier attempt.
        dedupe.unmark(str(job_id), hash_)
        return AdmissionResult(
            outcome=AdmissionOutcome.BREAKER_OPEN,
            canonical_url=canonical,
            url_hash=hash_,
            retry_after=breaker_result.retry_after,
        )

    acquire_result = politeness.try_acquire(host)
    if not acquire_result.granted:
        dedupe.unmark(str(job_id), hash_)  # retryable — see BREAKER_OPEN above
        return AdmissionResult(
            outcome=AdmissionOutcome.RATE_LIMITED,
            canonical_url=canonical,
            url_hash=hash_,
            retry_after=acquire_result.wait_seconds,
        )

    return AdmissionResult(
        outcome=AdmissionOutcome.ADMITTED, canonical_url=canonical, url_hash=hash_
    )


def increment_counter(job_id: uuid.UUID, column_name: str) -> None:
    """Atomically increment one of ``crawl_jobs``'s counters.

    Uses a single ``UPDATE ... SET col = col + 1`` statement rather than
    read-then-write in Python — the latter would race under concurrent
    workers incrementing the same job's counters (the exact class of bug
    Tasks 2.3-2.5 use Redis Lua scripts to avoid; here, a single atomic
    SQL statement is the equivalent fix). Public: Task 2.10's fetch_page
    reuses this for its own fetched/unchanged/changed/failed counters
    rather than re-implementing the same atomic-update pattern.
    """
    column = getattr(CrawlJob, column_name)
    with _session_factory()() as session:
        session.execute(
            update(CrawlJob).where(CrawlJob.id == job_id).values(**{column_name: column + 1})
        )
        session.commit()
