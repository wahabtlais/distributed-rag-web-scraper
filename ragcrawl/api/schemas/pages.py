"""Request/response schemas for ``/pages`` (IMPLEMENTATION_PLAN.md Task 7.3)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from ragcrawl.core.enums import PageState


class PageSummary(BaseModel):
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "id": "c1a2b3c4-d5e6-4f78-9a0b-1c2d3e4f5678",
                "job_id": "a1b2c3d4-e5f6-4a1b-9c3d-2f8e7a6b5c4d",
                "domain_id": "example.com",
                "url": "https://example.com/docs/pricing",
                "canonical_url": "https://example.com/docs/pricing",
                "depth": 2,
                "state": "active",
                "first_crawled_at": "2026-07-20T09:00:00Z",
                "last_crawled_at": "2026-07-26T09:00:00Z",
                "last_changed_at": "2026-07-25T09:00:00Z",
                "http_status": 200,
            }
        },
    }

    id: UUID
    job_id: UUID
    domain_id: str
    url: str
    canonical_url: str
    depth: int
    state: PageState
    first_crawled_at: datetime | None
    last_crawled_at: datetime | None
    last_changed_at: datetime | None
    http_status: int | None


class PageListResponse(BaseModel):
    items: list[PageSummary]
    next_cursor: str | None


class PageVersionSummary(BaseModel):
    model_config = {"from_attributes": True}

    id: UUID
    version_no: int
    title: str | None
    word_count: int | None
    language: str | None
    change_ratio: float | None
    fetched_at: datetime
    is_active: bool


class PageVersionDetail(PageVersionSummary):
    clean_text: str | None
    diff_from_previous: str | None


class PageDetail(PageSummary):
    current_version: PageVersionDetail | None = None
    raw_html: str | None = None
