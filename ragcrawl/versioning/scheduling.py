"""Adaptive recrawl interval scheduling (IMPLEMENTATION_PLAN.md Task 4.5,
ARCHITECTURE.md §11.10).

Real crawler behavior, cheaply: a page that keeps changing gets crawled
more often; a page that never changes gets crawled less often — no ML,
just a multiplicative backoff/advance clamped to sane bounds.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_MIN_INTERVAL_SECONDS = 60 * 60  # 1 hour floor
_MAX_INTERVAL_SECONDS = 30 * 24 * 60 * 60  # 30 day ceiling
_DEFAULT_INTERVAL_SECONDS = 24 * 60 * 60  # first-ever interval, before any signal exists

_CHANGED_MULTIPLIER = 0.5
_UNCHANGED_MULTIPLIER = 1.5


@dataclass(frozen=True)
class RecrawlSchedule:
    next_crawl_at: datetime
    crawl_interval_seconds: int


def compute_next_recrawl(
    *, changed: bool, current_interval_seconds: int | None, now: datetime | None = None
) -> RecrawlSchedule:
    """The next ``next_crawl_at``/``crawl_interval_seconds`` for a page,
    given whether this crawl found it changed. Written on every crawl
    outcome, per Task 4.5's acceptance criteria."""
    now = now or datetime.now(UTC)
    base_interval = current_interval_seconds or _DEFAULT_INTERVAL_SECONDS
    multiplier = _CHANGED_MULTIPLIER if changed else _UNCHANGED_MULTIPLIER
    new_interval = int(base_interval * multiplier)
    clamped = max(_MIN_INTERVAL_SECONDS, min(_MAX_INTERVAL_SECONDS, new_interval))
    return RecrawlSchedule(
        next_crawl_at=now + timedelta(seconds=clamped), crawl_interval_seconds=clamped
    )
