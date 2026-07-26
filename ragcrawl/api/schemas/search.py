"""Request/response schemas for ``/search`` (IMPLEMENTATION_PLAN.md Task 7.4)."""

from pydantic import BaseModel


class SearchResultItem(BaseModel):
    chunk_id: str
    score: float
    url: str
    title: str | None
    heading_path: str | None
    snippet: str


class SearchResponse(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {
                "query": "annual discount",
                "mode": "hybrid",
                "results": [
                    {
                        "chunk_id": "c1a2b3c4-d5e6-4f78-9a0b-1c2d3e4f5678",
                        "score": 0.91,
                        "url": "https://example.com/pricing",
                        "title": "Pricing",
                        "heading_path": "Pricing > Annual billing",
                        "snippet": "Save 20% when you choose annual billing.",
                    }
                ],
            }
        }
    }

    query: str
    mode: str
    results: list[SearchResultItem]
