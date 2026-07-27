"""Scheduler service: Celery Beat gated on Redis leader election
(IMPLEMENTATION_PLAN.md Task 2.16, ARCHITECTURE.md §5.2).

The scheduler is the one role that never scales — running two of them
must still produce exactly one stream of scheduled work, not double it.
``LeaderElectionScheduler`` gates Beat's own tick loop on a Redis lock: a
non-leader instance never dispatches anything, it just keeps trying to
take over, which is what makes a second replica a true hot standby
rather than a second source of duplicate periodic work.
"""

import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import redis as redis_lib
from celery.beat import PersistentScheduler
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import CrawlJobStatus, PageState
from ragcrawl.core.models import Chunk, CrawlJob, Page, PageVersion, StatsRollup
from ragcrawl.core.redis import LuaScriptRegistry, build_redis
from ragcrawl.tasks.app import app

# Per sweep — a page count, not a time budget, but it serves the same
# purpose ARCHITECTURE.md §5.2 names: "respecting a global budget so a
# recrawl storm can't starve a fresh crawl."
_RECRAWL_BUDGET_PER_SWEEP = 500
_RECRAWL_PRIORITY = 1  # ARCHITECTURE.md §9.1: scheduled recrawls are the lowest priority

_LEADER_KEY = "scheduler:leader"
_LEADER_TTL_SECONDS = 30
_STANDBY_POLL_SECONDS = 5.0
_ACQUIRE_SCRIPT_NAME = "beat_try_acquire_leadership"

# KEYS[1]: leader key. ARGV[1]: this instance's id. ARGV[2]: TTL seconds.
# Atomic "acquire if free, or renew if it's already ours" in one round
# trip — the same class of race Task 2.3's token bucket and Task 2.5's
# breaker probe-claim exist to avoid: a Python GET-then-SET pair would
# let two schedulers both see "lock is free" and both believe they're
# leader.
_ACQUIRE_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if current == false then
    redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
    return 1
elseif current == ARGV[1] then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
    return 1
else
    return 0
end
"""


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


@lru_cache
def _redis() -> redis_lib.Redis:
    return build_redis(get_settings())


@lru_cache
def _registry() -> LuaScriptRegistry:
    registry = LuaScriptRegistry(_redis())
    registry.register(_ACQUIRE_SCRIPT_NAME, _ACQUIRE_SCRIPT)
    return registry


def try_acquire_or_renew_leadership(
    instance_id: str, ttl_seconds: int = _LEADER_TTL_SECONDS
) -> bool:
    """True if ``instance_id`` is (now, or still) the leader.

    Safe to call on every tick: a leader's repeated calls renew its own
    TTL; a non-leader's calls are harmless no-ops that return False.
    """
    result = _registry().run(
        _ACQUIRE_SCRIPT_NAME, keys=[_LEADER_KEY], args=[instance_id, ttl_seconds]
    )
    return bool(int(result))


def current_leader() -> str | None:
    """The current leader's instance id, or None if the lock is free
    (e.g. the previous leader died and its TTL has since expired)."""
    value = _redis().get(_LEADER_KEY)
    return str(value) if value else None


_INSTANCE_ID = uuid.uuid4().hex


class LeaderElectionScheduler(PersistentScheduler):  # type: ignore[misc]
    """Celery Beat scheduler class (``celery beat --scheduler``) that only
    ever dispatches due tasks while this process holds ``scheduler:leader``.
    """

    def tick(self, *args: object, **kwargs: object) -> float:
        if not try_acquire_or_renew_leadership(_INSTANCE_ID):
            return _STANDBY_POLL_SECONDS
        return super().tick(*args, **kwargs)  # type: ignore[no-any-return]


#! Periodic tasks (ARCHITECTURE.md §5.2). Real implementations land with
#! their own tasks — Task 4.6 (recrawl planner, needs Task 4.5's adaptive
#! next_crawl_at first), the DLQ/stats work in Phase 7 — registered now,
#! stubbed, so the schedule and the leader-election mechanism are real and
#! testable today rather than retrofitted later.
app.conf.beat_schedule = {
    "recrawl-planner": {"task": "ragcrawl.tasks.beat.recrawl_planner", "schedule": 60.0},
    "dlq-sweeper": {"task": "ragcrawl.tasks.beat.dlq_sweeper", "schedule": 300.0},
    "stats-rollup": {"task": "ragcrawl.tasks.beat.stats_rollup", "schedule": 60.0},
    "job-completion-sweeper": {
        "task": "ragcrawl.tasks.beat.job_completion_sweeper",
        "schedule": 20.0,
    },
}
app.conf.task_routes["ragcrawl.tasks.beat.*"] = {"queue": "q.fetch"}


@app.task(name="ragcrawl.tasks.beat.recrawl_planner")  # type: ignore[untyped-decorator]
def recrawl_planner() -> None:
    """Selects pages whose ``next_crawl_at <= now()`` and re-enqueues
    them at the lowest priority, bounded by a global budget so a recrawl
    sweep never starves an interactive crawl (Task 4.6, ARCHITECTURE.md
    §5.2, §9.1)."""
    with _session_factory()() as session:
        due_pages = (
            session.execute(
                select(Page)
                .join(CrawlJob, Page.job_id == CrawlJob.id)
                .where(
                    Page.next_crawl_at.is_not(None),
                    Page.next_crawl_at <= datetime.now(UTC),
                    CrawlJob.status.not_in((CrawlJobStatus.PAUSED, CrawlJobStatus.CANCELLED)),
                )
                .limit(_RECRAWL_BUDGET_PER_SWEEP)
            )
            .scalars()
            .all()
        )
        for page in due_pages:
            app.send_task(
                "ragcrawl.tasks.fetch.fetch_page",
                kwargs={
                    "page_id": str(page.id),
                    "url": page.canonical_url,
                    "job_id": str(page.job_id),
                },
                priority=_RECRAWL_PRIORITY,
            )


@app.task(name="ragcrawl.tasks.beat.job_completion_sweeper")  # type: ignore[untyped-decorator]
def job_completion_sweeper() -> None:
    """Marks a ``queued``/``running`` job ``completed`` once every URL it
    has ever discovered has a terminal outcome (``fetched + failed ==
    discovered``).

    A real, previously-undiscovered gap: nothing anywhere else in the
    codebase ever set a job's status to anything but its initial `queued`
    (aside from the manual pause/resume/cancel endpoints) — a job that
    finished 100% of its work still showed `queued` forever. Found live
    while demoing (docs/DECISIONS.md, Task 11.1).

    `discovered > 0` excludes a job that hasn't even started yet (both
    counters at zero would otherwise look trivially "complete"). This can
    also *reopen* a job — see `admit_and_enqueue` in `ragcrawl.tasks.fetch`,
    which flips a completed job back to `running` the moment new discovery
    admits another URL for it, so a stale "completed" label can't outlive
    new work arriving (e.g. a slow `process_page` finding fresh links after
    the sweep already ran).
    """
    with _session_factory()() as session:
        session.execute(
            update(CrawlJob)
            .where(
                CrawlJob.status.in_((CrawlJobStatus.QUEUED, CrawlJobStatus.RUNNING)),
                CrawlJob.discovered > 0,
                CrawlJob.discovered == CrawlJob.fetched + CrawlJob.failed,
            )
            .values(status=CrawlJobStatus.COMPLETED, finished_at=datetime.now(UTC))
        )
        session.commit()


@app.task(name="ragcrawl.tasks.beat.dlq_sweeper")  # type: ignore[untyped-decorator]
def dlq_sweeper() -> None:
    """Ages out old ``dead_letters`` entries and alerts on threshold
    breach. Stub — Phase 7."""


@app.task(name="ragcrawl.tasks.beat.stats_rollup")  # type: ignore[untyped-decorator]
def stats_rollup() -> None:
    """Materializes crawl throughput for the just-completed minute into
    ``stats_rollup`` (Task 7.6, ARCHITECTURE.md §7.17) — ``GET /stats``
    reads this one small table instead of aggregating raw ``pages``/
    ``page_versions``/``chunks`` by scanning every row on every request.
    Upserts so a re-run (e.g. after a worker restart) is idempotent rather
    than double-counting the same minute.
    """
    bucket_end = datetime.now(UTC).replace(second=0, microsecond=0)
    bucket_start = bucket_end - timedelta(minutes=1)

    with _session_factory()() as session:
        pages_fetched = session.execute(
            select(func.count())
            .select_from(Page)
            .where(Page.last_crawled_at >= bucket_start, Page.last_crawled_at < bucket_end)
        ).scalar_one()
        pages_failed = session.execute(
            select(func.count())
            .select_from(Page)
            .where(
                Page.state == PageState.FAILED,
                Page.last_crawled_at >= bucket_start,
                Page.last_crawled_at < bucket_end,
            )
        ).scalar_one()
        versions_created = session.execute(
            select(func.count())
            .select_from(PageVersion)
            .where(PageVersion.fetched_at >= bucket_start, PageVersion.fetched_at < bucket_end)
        ).scalar_one()
        chunks_indexed = session.execute(
            select(func.count())
            .select_from(Chunk)
            .where(Chunk.created_at >= bucket_start, Chunk.created_at < bucket_end)
        ).scalar_one()
        p50, p95 = session.execute(
            select(
                func.percentile_cont(0.5).within_group(Page.fetch_latency_ms),
                func.percentile_cont(0.95).within_group(Page.fetch_latency_ms),
            ).where(
                Page.last_crawled_at >= bucket_start,
                Page.last_crawled_at < bucket_end,
                Page.fetch_latency_ms.is_not(None),
            )
        ).one()

        values = {
            "minute_bucket": bucket_start,
            "pages_fetched": pages_fetched,
            "pages_failed": pages_failed,
            "versions_created": versions_created,
            "chunks_indexed": chunks_indexed,
            "fetch_latency_p50_ms": p50,
            "fetch_latency_p95_ms": p95,
        }
        stmt = pg_insert(StatsRollup).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["minute_bucket"],
            set_={k: getattr(stmt.excluded, k) for k in values if k != "minute_bucket"},
        )
        session.execute(stmt)
        session.commit()
