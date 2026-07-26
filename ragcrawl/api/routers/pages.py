"""Pages and version-history endpoints (IMPLEMENTATION_PLAN.md Task 7.3,
ARCHITECTURE.md §14).

Cursor pagination, not offset: ``pages.id`` (a UUID, immutable once
created) is the keyset — a query anchored past a given id is unaffected by
concurrent inserts elsewhere in the id space, unlike ``OFFSET N`` whose
meaning shifts under concurrent writes.
"""

import binascii
import uuid
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ragcrawl.api.deps import get_session_factory, require_api_key_for_reads
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.api.schemas.pages import (
    PageDetail,
    PageListResponse,
    PageSummary,
    PageVersionDetail,
    PageVersionSummary,
)
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import Page, PageVersion

router = APIRouter(
    prefix="/pages", tags=["pages"], dependencies=[Depends(require_api_key_for_reads)]
)

_DEFAULT_LIMIT = 50


def _encode_cursor(page_id: uuid.UUID) -> str:
    return urlsafe_b64encode(str(page_id).encode()).decode()


def _decode_cursor(cursor: str) -> uuid.UUID:
    try:
        return uuid.UUID(urlsafe_b64decode(cursor.encode()).decode())
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid cursor"
        ) from exc


@router.get(
    "",
    response_model=Envelope[PageListResponse],
    summary="List crawled pages",
    description=(
        "Cursor-paginated (not offset) — pass the previous response's "
        "`next_cursor` to fetch the next page. Filterable by domain, job, "
        "state, and last-changed timestamp."
    ),
)
async def list_pages(
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    domain: str | None = None,
    job_id: uuid.UUID | None = None,
    state: PageState | None = None,
    changed_since: datetime | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = _DEFAULT_LIMIT,
) -> Envelope[PageListResponse]:
    stmt = select(Page).order_by(Page.id)
    if domain is not None:
        stmt = stmt.where(Page.domain_id == domain)
    if job_id is not None:
        stmt = stmt.where(Page.job_id == job_id)
    if state is not None:
        stmt = stmt.where(Page.state == state)
    if changed_since is not None:
        stmt = stmt.where(Page.last_changed_at >= changed_since)
    if cursor is not None:
        stmt = stmt.where(Page.id > _decode_cursor(cursor))
    stmt = stmt.limit(limit)

    async with session_factory() as session:
        pages = list((await session.execute(stmt)).scalars())

    next_cursor = _encode_cursor(pages[-1].id) if len(pages) == limit else None
    return Envelope(
        data=PageListResponse(
            items=[PageSummary.model_validate(page) for page in pages], next_cursor=next_cursor
        )
    )


@router.get(
    "/{page_id}",
    response_model=Envelope[PageDetail],
    summary="Get a page and its current version",
    description="Set `include_raw_html=true` to also return the current version's raw HTML.",
)
async def get_page(
    page_id: uuid.UUID,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    include_raw_html: bool = False,
) -> Envelope[PageDetail]:
    async with session_factory() as session:
        page = await session.get(Page, page_id)
        if page is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="page not found")
        version = (
            await session.get(PageVersion, page.current_version_id)
            if page.current_version_id is not None
            else None
        )

    detail = PageDetail(
        **PageSummary.model_validate(page).model_dump(),
        current_version=PageVersionDetail.model_validate(version) if version is not None else None,
        raw_html=version.raw_html if include_raw_html and version is not None else None,
    )
    return Envelope(data=detail)


@router.get(
    "/{page_id}/versions",
    response_model=Envelope[list[PageVersionSummary]],
    summary="List a page's version history",
)
async def list_versions(
    page_id: uuid.UUID,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[list[PageVersionSummary]]:
    async with session_factory() as session:
        page = await session.get(Page, page_id)
        if page is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="page not found")
        stmt = (
            select(PageVersion)
            .where(PageVersion.page_id == page_id)
            .order_by(PageVersion.version_no)
        )
        versions = list((await session.execute(stmt)).scalars())
    return Envelope(data=[PageVersionSummary.model_validate(v) for v in versions])


@router.get(
    "/{page_id}/versions/{version_no}",
    response_model=Envelope[PageVersionDetail],
    summary="Get a specific page version",
)
async def get_version(
    page_id: uuid.UUID,
    version_no: int,
    session_factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> Envelope[PageVersionDetail]:
    async with session_factory() as session:
        stmt = select(PageVersion).where(
            PageVersion.page_id == page_id, PageVersion.version_no == version_no
        )
        version = (await session.execute(stmt)).scalar_one_or_none()
        if version is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="version not found")
    return Envelope(data=PageVersionDetail.model_validate(version))
