"""Structured logging with trace propagation (IMPLEMENTATION_PLAN.md Task 1.2).

Configures structlog for JSON output in production and a readable console
renderer in development, routes stdlib ``logging`` through the same
pipeline, and exposes a ``trace_id`` that is bound via ``contextvars`` so it
survives across the async API → Celery task → subtask boundary
(ARCHITECTURE.md §7.17).
"""

import logging
import sys
import uuid

import structlog

from ragcrawl.core.config import Settings

_SHARED_PROCESSORS: list[structlog.typing.Processor] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    structlog.processors.StackInfoRenderer(),
    structlog.processors.format_exc_info,
]


def configure_logging(settings: Settings) -> None:
    """Configure structlog and route stdlib logging through it.

    Idempotent — safe to call once at process startup for every role
    (api, scheduler, each worker kind).
    """
    renderer: structlog.typing.Processor = (
        structlog.processors.JSONRenderer()
        if settings.log_format == "json"
        else structlog.dev.ConsoleRenderer()
    )

    structlog.configure(
        processors=[
            *_SHARED_PROCESSORS,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper())
        ),
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(settings.log_level.upper())


def new_trace_id() -> str:
    """Generate a new opaque trace id."""
    return uuid.uuid4().hex


def bind_trace(trace_id: str | None = None) -> str:
    """Bind a trace id to the current context, generating one if not given.

    Returns the trace id that was bound, so callers can propagate it
    (e.g. into a Celery task payload or an ``X-Trace-Id`` response header).
    """
    resolved = trace_id or new_trace_id()
    structlog.contextvars.bind_contextvars(trace_id=resolved)
    return resolved


def get_trace_id() -> str | None:
    """Return the trace id bound to the current context, if any."""
    trace_id = structlog.contextvars.get_contextvars().get("trace_id")
    return trace_id if isinstance(trace_id, str) else None
