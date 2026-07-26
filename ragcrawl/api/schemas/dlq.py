"""Request/response schemas for ``/dlq`` (IMPLEMENTATION_PLAN.md Task 7.7)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from ragcrawl.core.enums import DeadLetterStatus, ErrorType


class DeadLetterItem(BaseModel):
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "id": "b3f1c2a4-5e6d-4a1b-9c3d-2f8e7a6b5c4d",
                "task_name": "ragcrawl.tasks.fetch.fetch_page",
                "url": "https://example.com/page",
                "domain_id": "example.com",
                "job_id": "a1b2c3d4-e5f6-4a1b-9c3d-2f8e7a6b5c4d",
                "error_type": "transient_network",
                "error_message": "Connection timed out",
                "attempts": 3,
                "first_failed_at": "2026-07-26T10:00:00Z",
                "last_failed_at": "2026-07-26T10:05:00Z",
                "status": "open",
            }
        },
    }

    id: UUID
    task_name: str
    url: str | None
    domain_id: str | None
    job_id: UUID | None
    error_type: ErrorType
    error_message: str
    attempts: int
    first_failed_at: datetime
    last_failed_at: datetime
    status: DeadLetterStatus


class DlqGroupSummary(BaseModel):
    error_type: ErrorType
    count: int


class DlqListResponse(BaseModel):
    items: list[DeadLetterItem]
    grouped_by_error_type: list[DlqGroupSummary]


class DlqRequeueBulkRequest(BaseModel):
    error_type: ErrorType | None = None
    domain: str | None = None
    job_id: UUID | None = None


class DlqRequeueResponse(BaseModel):
    requeued_ids: list[UUID]
