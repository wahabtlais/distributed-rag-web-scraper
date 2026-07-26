"""FastAPI dependency providers (IMPLEMENTATION_PLAN.md Task 1.11, 2.15).

Reads the async engine, Redis client, and session factory built once in
``main.py``'s lifespan and stored on ``app.state``, rather than
constructing new ones per request.
"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.api.ratelimit import check_rate_limit
from ragcrawl.core.config import get_settings


def get_engine(request: Request) -> AsyncEngine:
    return request.app.state.engine  # type: ignore[no-any-return]


def get_redis(request: Request) -> Redis:
    return request.app.state.redis  # type: ignore[no-any-return]


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.session_factory  # type: ignore[no-any-return]


def get_sync_session_factory(request: Request) -> sessionmaker[Session]:
    """``ragcrawl.rag.*`` (Phase 6) is built on sync sessions — see
    ``main.py``'s lifespan for why the API keeps a second, sync engine
    around rather than making that whole pipeline async."""
    return request.app.state.sync_session_factory  # type: ignore[no-any-return]


def _retry_after(seconds: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="rate limit exceeded",
        headers={"Retry-After": str(seconds)},
    )


async def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> str:
    """ARCHITECTURE.md §14: API-key auth via ``X-API-Key`` on mutating and
    expensive endpoints — ``/crawl`` is explicitly named. Returns the
    validated key so a caller can also rate-limit by it."""
    settings = get_settings()
    if x_api_key is None or x_api_key != settings.api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="missing or invalid X-API-Key"
        )
    return x_api_key


async def require_api_key_for_reads(
    x_api_key: Annotated[str | None, Header()] = None,
) -> str | None:
    """Read-only endpoints only require the key when
    ``api_require_auth_for_reads`` is on (default) — lets an operator open
    them up for a public/demo deployment without touching every route."""
    if not get_settings().api_require_auth_for_reads:
        return x_api_key
    return await require_api_key(x_api_key)


async def rate_limit_cheap(
    api_key: Annotated[str, Depends(require_api_key)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> None:
    settings = get_settings()
    result = await check_rate_limit(
        redis, api_key, tier="cheap", limit_rps=settings.api_rate_limit_rps
    )
    if not result.allowed:
        raise _retry_after(result.retry_after_seconds)


async def rate_limit_expensive(
    api_key: Annotated[str, Depends(require_api_key)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> None:
    settings = get_settings()
    result = await check_rate_limit(
        redis, api_key, tier="expensive", limit_rps=settings.api_rate_limit_rps_expensive
    )
    if not result.allowed:
        raise _retry_after(result.retry_after_seconds)
