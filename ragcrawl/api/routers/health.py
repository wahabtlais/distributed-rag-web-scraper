"""Liveness and readiness endpoints (IMPLEMENTATION_PLAN.md Task 1.11)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from ragcrawl.api.deps import get_engine, get_redis
from ragcrawl.core.db import aping as db_aping
from ragcrawl.core.redis import aping as redis_aping

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    summary="Liveness probe",
    description="Process liveness only — no dependency checked, always fast.",
    responses={200: {"content": {"application/json": {"example": {"status": "ok"}}}}},
)
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/ready",
    summary="Readiness probe",
    description=(
        "Readiness: both Postgres and Redis must be reachable. Returns 503 if either is down."
    ),
    responses={
        200: {"content": {"application/json": {"example": {"database": True, "redis": True}}}},
        503: {"content": {"application/json": {"example": {"database": False, "redis": True}}}},
    },
)
async def ready(
    response: Response,
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> dict[str, bool]:
    db_ok = await db_aping(engine)
    redis_ok = await redis_aping(redis)
    if not (db_ok and redis_ok):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"database": db_ok, "redis": redis_ok}
