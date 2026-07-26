"""Response schema for ``GET /stats`` (IMPLEMENTATION_PLAN.md Task 7.6)."""

from pydantic import BaseModel


class StatsResponse(BaseModel):
    model_config = {
        "json_schema_extra": {
            "example": {
                "pages_per_minute": 12.5,
                "error_rate": 0.02,
                "dlq_depth": 3,
                "workers_by_role": {"fetch": 2, "render": 1, "process": 1, "embed": 1},
                "queue_depths": {
                    "q.fetch": 4,
                    "q.render": 0,
                    "q.process": 1,
                    "q.embed": 0,
                    "q.dlq": 3,
                },
                "fetch_latency_p50_ms": 240.0,
                "fetch_latency_p95_ms": 890.0,
                "versions_created_last_hour": 58,
                "chunks_indexed_last_hour": 412,
            }
        }
    }

    pages_per_minute: float
    error_rate: float
    dlq_depth: int
    workers_by_role: dict[str, int]
    queue_depths: dict[str, int]
    fetch_latency_p50_ms: float | None
    fetch_latency_p95_ms: float | None
    versions_created_last_hour: int
    chunks_indexed_last_hour: int
