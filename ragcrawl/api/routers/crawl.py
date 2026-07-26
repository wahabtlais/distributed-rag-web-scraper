"""Crawl job creation, status, and lifecycle control (IMPLEMENTATION_PLAN.md
Task 2.15, ARCHITECTURE.md §14).
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ragcrawl.api.deps import get_session_factory, rate_limit_cheap
from ragcrawl.api.schemas.crawl import CrawlCreateRequest, CrawlCreateResponse, CrawlStatusResponse
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.core.enums import CrawlJobStatus
from ragcrawl.core.models import CrawlJob
from ragcrawl.tasks.fetch import admit_seed_urls

router = APIRouter(prefix="/crawl", tags=["crawl"], dependencies=[Depends(rate_limit_cheap)])

_PAUSABLE = (CrawlJobStatus.QUEUED, CrawlJobStatus.RUNNING)
_RESUMABLE = (CrawlJobStatus.PAUSED,)
_CANCELLABLE = (CrawlJobStatus.QUEUED, CrawlJobStatus.RUNNING, CrawlJobStatus.PAUSED)


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Envelope[CrawlCreateResponse],
    summary="Start a crawl job",
)
async def create_crawl(
    body: CrawlCreateRequest,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[CrawlCreateResponse]:
    """Validates and registers a crawl, then returns immediately —
    admission (robots.txt fetches, dedupe/breaker/rate-limit checks) is
    real I/O that would blow the <200ms budget if done inline, so it's
    handed off to ``admit_seed_urls`` instead of run here.
    """
    job_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(
            CrawlJob(
                id=job_id,
                name=body.name,
                seed_urls=body.seed_urls,
                allow_patterns=body.allow_patterns,
                deny_patterns=body.deny_patterns,
                max_depth=body.max_depth,
                max_pages=body.max_pages,
                render_policy=body.render_policy,
                status=CrawlJobStatus.QUEUED,
            )
        )
        await session.commit()

    admit_seed_urls.delay(str(job_id), body.seed_urls)
    return Envelope(data=CrawlCreateResponse(job_id=job_id))


@router.get("/{job_id}", response_model=Envelope[CrawlStatusResponse], summary="Get crawl status")
async def get_crawl(
    job_id: uuid.UUID,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[CrawlStatusResponse]:
    """Current status and progress counters for a single crawl job."""
    job = await _get_job_or_404(session_factory, job_id)
    return Envelope(data=CrawlStatusResponse.model_validate(job))


@router.post(
    "/{job_id}/pause", response_model=Envelope[CrawlStatusResponse], summary="Pause a crawl job"
)
async def pause_crawl(
    job_id: uuid.UUID,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[CrawlStatusResponse]:
    """Only valid from ``queued``/``running``. Workers check the status flag
    themselves and drop their own tasks — this never purges in-flight work."""
    job = await _transition(session_factory, job_id, _PAUSABLE, CrawlJobStatus.PAUSED)
    return Envelope(data=CrawlStatusResponse.model_validate(job))


@router.post(
    "/{job_id}/resume", response_model=Envelope[CrawlStatusResponse], summary="Resume a crawl job"
)
async def resume_crawl(
    job_id: uuid.UUID,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[CrawlStatusResponse]:
    """Only valid from ``paused``."""
    job = await _transition(session_factory, job_id, _RESUMABLE, CrawlJobStatus.RUNNING)
    return Envelope(data=CrawlStatusResponse.model_validate(job))


@router.post(
    "/{job_id}/cancel", response_model=Envelope[CrawlStatusResponse], summary="Cancel a crawl job"
)
async def cancel_crawl(
    job_id: uuid.UUID,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[CrawlStatusResponse]:
    """Only valid from ``queued``/``running``/``paused``. Terminal — a
    cancelled job cannot be resumed."""
    job = await _transition(
        session_factory, job_id, _CANCELLABLE, CrawlJobStatus.CANCELLED, set_finished=True
    )
    return Envelope(data=CrawlStatusResponse.model_validate(job))


async def _get_job_or_404(
    session_factory: async_sessionmaker[AsyncSession], job_id: uuid.UUID
) -> CrawlJob:
    async with session_factory() as session:
        job = await session.get(CrawlJob, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="crawl job not found")
    return job


async def _transition(
    session_factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    allowed_from: tuple[CrawlJobStatus, ...],
    new_status: CrawlJobStatus,
    *,
    set_finished: bool = False,
) -> CrawlJob:
    """Workers themselves check ``crawl_jobs.status`` and drop their own
    tasks for paused/cancelled jobs (``ragcrawl.tasks.fetch._job_should_halt``)
    — this endpoint only ever flips the flag; it never reaches into the
    broker to purge or terminate in-flight work.
    """
    async with session_factory() as session:
        job = await session.get(CrawlJob, job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="crawl job not found")
        if job.status not in allowed_from:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot move job from {job.status.value!r} to {new_status.value!r}",
            )
        job.status = new_status
        if set_finished:
            job.finished_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(job)
        return job
