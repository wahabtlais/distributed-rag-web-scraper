"""RFC 7807 problem-details error handling (IMPLEMENTATION_PLAN.md Task 7.1,
ARCHITECTURE.md §14). An unhandled exception must never leak a stack trace
to the client, but must always carry a ``trace_id`` that greps straight to
server logs.
"""

from http import HTTPStatus

import structlog
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ragcrawl.core.logging import get_trace_id

_PROBLEM_JSON = "application/problem+json"
_logger = structlog.get_logger()


def _request_trace_id(request: Request) -> str | None:
    """Prefer ``request.state`` over the structlog contextvar: when an
    exception propagates out of ``BaseHTTPMiddleware``'s ``call_next()``,
    the contextvar does not reliably survive that boundary, but
    ``request.state`` is part of the same ASGI scope dict throughout."""
    state_trace_id = getattr(request.state, "trace_id", None)
    return state_trace_id if isinstance(state_trace_id, str) else get_trace_id()


def problem_response(
    *,
    status_code: int,
    detail: object,
    trace_id: str | None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    response = JSONResponse(
        status_code=status_code,
        media_type=_PROBLEM_JSON,
        content={
            "type": "about:blank",
            "title": HTTPStatus(status_code).phrase,
            "status": status_code,
            "detail": detail,
            "trace_id": trace_id,
        },
        headers=headers,
    )
    if trace_id is not None:
        response.headers["X-Trace-Id"] = trace_id
    return response


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        # exc.headers (e.g. Retry-After on a 429) must be forwarded
        # explicitly — building our own response here bypasses FastAPI's
        # default handler, which is what normally copies them over.
        return problem_response(
            status_code=exc.status_code,
            detail=str(exc.detail),
            trace_id=_request_trace_id(request),
            headers=dict(exc.headers) if exc.headers else None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # exc.errors() can carry non-JSON-serializable values (e.g. the raw
        # exception instance in a custom validator's "ctx") — jsonable_encoder
        # is what FastAPI's own default handler uses to sanitize this.
        return problem_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=jsonable_encoder(exc.errors()),
            trace_id=_request_trace_id(request),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        trace_id = _request_trace_id(request)
        _logger.error("unhandled_exception", trace_id=trace_id, exc_info=exc)
        return problem_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="an internal error occurred",
            trace_id=trace_id,
        )
