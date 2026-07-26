"""Request/response schemas for ``/domains`` (IMPLEMENTATION_PLAN.md Task 7.7)."""

from datetime import datetime

from pydantic import BaseModel

from ragcrawl.core.enums import BreakerState, RenderPolicy


class DomainDetail(BaseModel):
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "host": "example.com",
                "robots_txt": "User-agent: *\nCrawl-delay: 2\n",
                "robots_fetched_at": "2026-07-26T08:00:00Z",
                "crawl_delay_seconds": 2.0,
                "max_rps": 0.5,
                "max_concurrency": 2,
                "render_policy": "auto",
                "user_agent": "ragcrawl-bot/1.0",
                "is_blocked": False,
                "breaker_state": "closed",
                "consecutive_failures": 0,
            }
        },
    }

    host: str
    robots_txt: str | None
    robots_fetched_at: datetime | None
    crawl_delay_seconds: float | None
    max_rps: float
    max_concurrency: int
    render_policy: RenderPolicy
    user_agent: str | None
    is_blocked: bool
    breaker_state: BreakerState
    consecutive_failures: int


class DomainPatchRequest(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {"max_rps": 0.5, "max_concurrency": 2, "render_policy": "auto"}
        }
    }

    max_rps: float | None = None
    max_concurrency: int | None = None
    render_policy: RenderPolicy | None = None
