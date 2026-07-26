"""FastAPI application factory: lifespan-managed clients, trace-id
middleware, CORS, RFC 7807 error envelopes (IMPLEMENTATION_PLAN.md Task
1.11, 2.15; ARCHITECTURE.md §14).
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from ragcrawl.api.errors import register_exception_handlers
from ragcrawl.api.routers import ask, crawl, dlq, domains, health, pages, search, stats
from ragcrawl.core.config import get_settings
from ragcrawl.core.db import (
    build_async_engine,
    build_async_session_factory,
    build_engine,
    build_session_factory,
)
from ragcrawl.core.logging import bind_trace, configure_logging
from ragcrawl.core.redis import build_async_redis

_VITE_DEV_ORIGIN = "http://localhost:5173"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings)

    engine = build_async_engine(settings)
    redis = build_async_redis(settings)
    app.state.engine = engine
    app.state.redis = redis
    app.state.session_factory = build_async_session_factory(engine)
    # ragcrawl.rag.* (Phase 6) is built on sync SQLAlchemy sessions, matching
    # every other non-API consumer (Celery tasks, the CLI) — a second, sync
    # engine lets /search and /ask reuse that code directly instead of an
    # async rewrite of the whole RAG pipeline under time pressure. /search
    # offloads to a thread pool (ragcrawl.rag.retrieval has no async parts
    # at all); /ask's own function is already async (it awaits the LLM
    # call) and only its brief, fast DB portions run inline.
    sync_engine = build_engine(settings)
    app.state.sync_session_factory = build_session_factory(sync_engine)

    try:
        yield
    finally:
        await engine.dispose()
        await redis.aclose()
        sync_engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="ragcrawl", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[_VITE_DEV_ORIGIN],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def trace_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Each request runs in its own asyncio Task, which gets its own copy
        # of the contextvars context on creation — so this clear() protects
        # against stale state within a single task being reused (e.g. by a
        # test client), not against leakage between concurrent requests.
        structlog.contextvars.clear_contextvars()
        trace_id = bind_trace(request.headers.get("x-trace-id"))
        # Also on request.state, not just the structlog contextvar: when an
        # exception propagates out of call_next(), Starlette's
        # BaseHTTPMiddleware (which backs this decorator) re-raises it from
        # a separate internal task, and that boundary does not reliably
        # carry the contextvar back to whichever middleware/handler ends up
        # building the error response — request.state is part of the ASGI
        # scope dict instead, which *is* the same object throughout.
        request.state.trace_id = trace_id
        response = await call_next(request)
        response.headers["X-Trace-Id"] = trace_id
        return response

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(crawl.router, prefix="/api/v1")
    app.include_router(pages.router, prefix="/api/v1")
    app.include_router(search.router, prefix="/api/v1")
    app.include_router(ask.router, prefix="/api/v1")
    app.include_router(stats.router, prefix="/api/v1")
    app.include_router(dlq.router, prefix="/api/v1")
    app.include_router(domains.router, prefix="/api/v1")
    return app


app = create_app()
