"""``GET /dlq``, ``POST /dlq/{id}/requeue``, ``POST /dlq/requeue-bulk``
(IMPLEMENTATION_PLAN.md Task 7.7, ARCHITECTURE.md §14).

Grouping by ``error_type`` is how an operator spots a shared root cause —
a hundred dead letters that are all ``transient_network`` against one
domain is a different problem than a hundred spread across every type.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ragcrawl.api.deps import get_session_factory, rate_limit_cheap
from ragcrawl.api.schemas.dlq import (
    DeadLetterItem,
    DlqGroupSummary,
    DlqListResponse,
    DlqRequeueBulkRequest,
    DlqRequeueResponse,
)
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.core.enums import DeadLetterStatus, ErrorType
from ragcrawl.core.models import DeadLetter
from ragcrawl.tasks.dlq import requeue

router = APIRouter(prefix="/dlq", tags=["dlq"], dependencies=[Depends(rate_limit_cheap)])


@router.get(
    "",
    response_model=Envelope[DlqListResponse],
    summary="List dead letters",
    description=(
        "Filterable by error_type/domain/job_id/status; also returns counts grouped by error_type."
    ),
)
async def list_dlq(
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    error_type: ErrorType | None = None,
    domain: str | None = None,
    job_id: uuid.UUID | None = None,
    dlq_status: DeadLetterStatus | None = None,
    limit: int = 100,
) -> Envelope[DlqListResponse]:
    stmt = select(DeadLetter).order_by(DeadLetter.first_failed_at.desc()).limit(limit)
    group_stmt = select(DeadLetter.error_type, func.count()).group_by(DeadLetter.error_type)
    for column, value in (
        (DeadLetter.error_type, error_type),
        (DeadLetter.domain_id, domain),
        (DeadLetter.job_id, job_id),
        (DeadLetter.status, dlq_status),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
            group_stmt = group_stmt.where(column == value)

    async with session_factory() as session:
        items = list((await session.execute(stmt)).scalars())
        groups = (await session.execute(group_stmt)).all()

    return Envelope(
        data=DlqListResponse(
            items=[DeadLetterItem.model_validate(item) for item in items],
            grouped_by_error_type=[
                DlqGroupSummary(error_type=error_type_value, count=count)
                for error_type_value, count in groups
            ],
        )
    )


@router.post(
    "/{dead_letter_id}/requeue",
    response_model=Envelope[DlqRequeueResponse],
    summary="Replay one dead letter",
    description=(
        "Re-dispatches the original task from its stored payload, with attempts reset to 0."
    ),
)
async def requeue_one(dead_letter_id: uuid.UUID) -> Envelope[DlqRequeueResponse]:
    try:
        await run_in_threadpool(requeue, dead_letter_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Envelope(data=DlqRequeueResponse(requeued_ids=[dead_letter_id]))


@router.post(
    "/requeue-bulk",
    response_model=Envelope[DlqRequeueResponse],
    summary="Replay a filtered set of dead letters",
    description=(
        "Requeues every `open` dead letter matching the given error_type/domain/job_id filters."
    ),
)
async def requeue_bulk(
    body: DlqRequeueBulkRequest,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[DlqRequeueResponse]:
    stmt = select(DeadLetter.id).where(DeadLetter.status == DeadLetterStatus.OPEN)
    for column, value in (
        (DeadLetter.error_type, body.error_type),
        (DeadLetter.domain_id, body.domain),
        (DeadLetter.job_id, body.job_id),
    ):
        if value is not None:
            stmt = stmt.where(column == value)

    async with session_factory() as session:
        ids = list((await session.execute(stmt)).scalars())

    for dead_letter_id in ids:
        await run_in_threadpool(requeue, dead_letter_id)

    return Envelope(data=DlqRequeueResponse(requeued_ids=ids))
