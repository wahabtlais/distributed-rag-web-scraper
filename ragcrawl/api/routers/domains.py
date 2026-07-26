"""``GET /domains``, ``PATCH /domains/{host}`` (IMPLEMENTATION_PLAN.md Task
7.7, ARCHITECTURE.md §8, §14).

The DoD for this endpoint is explicit: the API must never let an operator
configure a domain to be crawled *faster* than its own ``robots.txt``
``Crawl-delay`` allows. ``max_rps`` is the operator-facing knob, but the
politeness floor is ``crawl_delay_seconds`` — so a patch is only accepted
when ``1 / max_rps`` (the resulting delay between requests) is at least
that floor.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ragcrawl.api.deps import get_session_factory, rate_limit_cheap, require_api_key_for_reads
from ragcrawl.api.schemas.domains import DomainDetail, DomainPatchRequest
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.core.models import Domain

router = APIRouter(prefix="/domains", tags=["domains"])


@router.get(
    "",
    response_model=Envelope[list[DomainDetail]],
    dependencies=[Depends(require_api_key_for_reads)],
    summary="List known domains",
    description=(
        "Politeness config, robots.txt state, circuit-breaker state, and failure counters per host."
    ),
)
async def list_domains(
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[list[DomainDetail]]:
    async with session_factory() as session:
        domains = list((await session.execute(select(Domain).order_by(Domain.host))).scalars())
    return Envelope(data=[DomainDetail.model_validate(domain) for domain in domains])


@router.patch(
    "/{host}",
    response_model=Envelope[DomainDetail],
    dependencies=[Depends(rate_limit_cheap)],
    summary="Update a domain's crawl policy",
    description=(
        "Updates max_rps/max_concurrency/render_policy. Rejected (422) if the "
        "resulting max_rps would fetch faster than the domain's robots.txt "
        "Crawl-delay allows — the API can never be used to become less polite "
        "than robots.txt requires."
    ),
)
async def patch_domain(
    host: str,
    body: DomainPatchRequest,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[DomainDetail]:
    async with session_factory() as session:
        domain = await session.get(Domain, host)
        if domain is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="domain not found")

        effective_max_rps = body.max_rps if body.max_rps is not None else domain.max_rps
        if (
            domain.crawl_delay_seconds is not None
            and effective_max_rps > 0
            and (1.0 / effective_max_rps) < domain.crawl_delay_seconds
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"max_rps={effective_max_rps} would fetch faster than 1 request per "
                    f"{domain.crawl_delay_seconds}s, which robots.txt's Crawl-delay for "
                    f"{host!r} requires"
                ),
            )

        if body.max_rps is not None:
            domain.max_rps = body.max_rps
        if body.max_concurrency is not None:
            domain.max_concurrency = body.max_concurrency
        if body.render_policy is not None:
            domain.render_policy = body.render_policy

        await session.commit()
        await session.refresh(domain)

    return Envelope(data=DomainDetail.model_validate(domain))
