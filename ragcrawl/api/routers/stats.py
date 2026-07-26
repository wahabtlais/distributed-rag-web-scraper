"""``GET /stats`` — the evidence surface for horizontal scaling and system
health (IMPLEMENTATION_PLAN.md Task 7.6, ARCHITECTURE.md §7.17).

Reads ``stats_rollup`` (materialized per-minute by ``ragcrawl.tasks.beat.
stats_rollup``) rather than aggregating ``pages``/``page_versions``/
``chunks`` directly — the entire reason that table exists.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ragcrawl.api.deps import get_redis, get_session_factory, require_api_key_for_reads
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.api.schemas.stats import StatsResponse
from ragcrawl.core.enums import DeadLetterStatus
from ragcrawl.core.models import DeadLetter, StatsRollup
from ragcrawl.tasks.app import app as celery_app

router = APIRouter(
    prefix="/stats", tags=["stats"], dependencies=[Depends(require_api_key_for_reads)]
)

_ROLLUP_WINDOW_MINUTES = 60
_QUEUE_NAMES = ("q.fetch", "q.render", "q.process", "q.embed", "q.dlq")
_ROLE_BY_QUEUE = {
    "q.fetch": "fetch-worker",
    "q.render": "render-worker",
    "q.process": "process-worker",
    "q.embed": "embed-worker",
}


def _inspect_workers_by_role() -> dict[str, int]:
    """A real Celery control-API round trip (broker request/response with
    its own timeout) — sync, so it's run off the event loop."""
    active_queues = celery_app.control.inspect(timeout=1.0).active_queues() or {}
    counts: dict[str, int] = {}
    for queues in active_queues.values():
        for queue in queues:
            role = _ROLE_BY_QUEUE.get(queue.get("name", ""))
            if role:
                counts[role] = counts.get(role, 0) + 1
    return counts


async def _queue_depths(redis: Redis) -> dict[str, int]:
    return {name: await redis.llen(name) for name in _QUEUE_NAMES}


@router.get(
    "",
    response_model=Envelope[StatsResponse],
    summary="System-wide operational stats",
    description=(
        "Rolled-up throughput/latency counters, DLQ depth, worker roster by "
        "role, and per-queue depths — the dashboard's single data source."
    ),
)
async def get_stats(
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> Envelope[StatsResponse]:
    since = datetime.now(UTC) - timedelta(minutes=_ROLLUP_WINDOW_MINUTES)

    async with session_factory() as session:
        rollup_rows = list(
            (
                await session.execute(
                    select(StatsRollup)
                    .where(StatsRollup.minute_bucket >= since)
                    .order_by(StatsRollup.minute_bucket)
                )
            ).scalars()
        )
        dlq_depth = (
            await session.execute(
                select(func.count())
                .select_from(DeadLetter)
                .where(DeadLetter.status == DeadLetterStatus.OPEN)
            )
        ).scalar_one()

    total_fetched = sum(row.pages_fetched for row in rollup_rows)
    total_failed = sum(row.pages_failed for row in rollup_rows)
    total_versions = sum(row.versions_created for row in rollup_rows)
    total_chunks = sum(row.chunks_indexed for row in rollup_rows)
    minutes_covered = len(rollup_rows) or 1
    latest_with_latency = next(
        (row for row in reversed(rollup_rows) if row.fetch_latency_p50_ms is not None), None
    )

    workers_by_role = await run_in_threadpool(_inspect_workers_by_role)
    queue_depths = await _queue_depths(redis)

    return Envelope(
        data=StatsResponse(
            pages_per_minute=total_fetched / minutes_covered,
            error_rate=(total_failed / total_fetched) if total_fetched else 0.0,
            dlq_depth=dlq_depth,
            workers_by_role=workers_by_role,
            queue_depths=queue_depths,
            fetch_latency_p50_ms=(
                latest_with_latency.fetch_latency_p50_ms if latest_with_latency else None
            ),
            fetch_latency_p95_ms=(
                latest_with_latency.fetch_latency_p95_ms if latest_with_latency else None
            ),
            versions_created_last_hour=total_versions,
            chunks_indexed_last_hour=total_chunks,
        )
    )
