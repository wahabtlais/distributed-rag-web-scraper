"""Request/response schemas for ``/crawl`` (IMPLEMENTATION_PLAN.md Task 2.15)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from ragcrawl.core.enums import CrawlJobStatus, RenderPolicy
from ragcrawl.frontier.canonical import canonicalize


class CrawlCreateRequest(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {
                "name": "docs-site-crawl",
                "seed_urls": ["https://example.com/docs"],
                "allow_patterns": ["^https://example\\.com/docs/"],
                "deny_patterns": None,
                "max_depth": 3,
                "max_pages": 500,
                "render_policy": "auto",
            }
        }
    }

    name: str = Field(min_length=1, max_length=200)
    seed_urls: list[str] = Field(min_length=1)
    allow_patterns: list[str] | None = None
    deny_patterns: list[str] | None = None
    max_depth: int | None = Field(default=None, ge=0)
    max_pages: int | None = Field(default=None, ge=1)
    render_policy: RenderPolicy = RenderPolicy.AUTO

    @field_validator("seed_urls")
    @classmethod
    def _seeds_must_be_valid_urls(cls, value: list[str]) -> list[str]:
        for url in value:
            try:
                canonicalize(url)
            except ValueError as exc:
                raise ValueError(f"invalid seed URL {url!r}: {exc}") from exc
        return value


class CrawlCreateResponse(BaseModel):
    job_id: UUID


class CrawlStatusResponse(BaseModel):
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "id": "b3f1c2a4-5e6d-4a1b-9c3d-2f8e7a6b5c4d",
                "name": "docs-site-crawl",
                "status": "running",
                "discovered": 120,
                "fetched": 87,
                "skipped_robots": 3,
                "unchanged": 40,
                "changed": 47,
                "failed": 2,
                "dead_lettered": 1,
                "started_at": "2026-07-26T12:00:00Z",
                "finished_at": None,
            }
        },
    }

    id: UUID
    name: str
    status: CrawlJobStatus
    discovered: int
    fetched: int
    skipped_robots: int
    unchanged: int
    changed: int
    failed: int
    dead_lettered: int
    started_at: datetime | None
    finished_at: datetime | None
