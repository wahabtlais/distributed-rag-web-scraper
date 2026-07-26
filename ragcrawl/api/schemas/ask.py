"""Request/response schemas for ``/ask`` and ``/summarize``
(IMPLEMENTATION_PLAN.md Task 7.5)."""

from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ragcrawl.rag.retrieval import RetrievalMode


class AskRequest(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {
                "query": "What does the pricing page say about annual discounts?",
                "mode": "hybrid",
                "domain": "example.com",
                "job_id": None,
                "stream": False,
            }
        }
    }

    query: str = Field(min_length=1)
    mode: RetrievalMode = "hybrid"
    domain: str | None = None
    job_id: UUID | None = None
    stream: bool = True


class CitationOut(BaseModel):
    n: int
    url: str
    title: str | None
    snippet: str
    crawled_at: str
    version_no: int
    score: float


class AskResponse(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {
                "answer": "Annual plans get a 20% discount versus monthly billing [1].",
                "citations": [
                    {
                        "n": 1,
                        "url": "https://example.com/pricing",
                        "title": "Pricing",
                        "snippet": "Save 20% when you choose annual billing.",
                        "crawled_at": "2026-07-25T09:00:00Z",
                        "version_no": 3,
                        "score": 0.87,
                    }
                ],
                "refused": False,
                "degraded": [],
                "trace_id": "b3f1c2a4-5e6d-4a1b-9c3d-2f8e7a6b5c4d",
            }
        }
    }

    answer: str
    citations: list[CitationOut]
    refused: bool
    degraded: list[str]
    trace_id: str


class SummarizeRequest(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {"page_id": "b3f1c2a4-5e6d-4a1b-9c3d-2f8e7a6b5c4d", "domain": None}
        }
    }

    page_id: UUID | None = None
    domain: str | None = None

    @model_validator(mode="after")
    def _exactly_one_target(self) -> "SummarizeRequest":
        if (self.page_id is None) == (self.domain is None):
            raise ValueError("exactly one of page_id or domain must be given")
        return self


class SummarizeResponse(BaseModel):
    summary: str
