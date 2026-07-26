"""Dead letter capture — inspectable, replayable failure records
(IMPLEMENTATION_PLAN.md Task 2.9, ARCHITECTURE.md §16.2).

A DLQ that's a table, not a log: every task built on ``DeadLetterTask``
gets a ``dead_letters`` row on definitive failure (retries exhausted, or a
non-retryable error), carrying everything needed to replay it later.
"""

from functools import lru_cache
from typing import Any
from uuid import UUID

from celery import Task
from celery.result import AsyncResult
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import DeadLetterStatus, ErrorType
from ragcrawl.core.models import DeadLetter
from ragcrawl.tasks.app import app

_ERROR_TYPE_BY_EXCEPTION_NAME: dict[str, ErrorType] = {
    "TransientNetworkError": ErrorType.TRANSIENT_NETWORK,
    "ServerTransientError": ErrorType.SERVER_TRANSIENT,
    "ThrottledError": ErrorType.THROTTLING,
    "BlockedError": ErrorType.IP_BLOCK,
    "PermanentClientError": ErrorType.PERMANENT_CLIENT,
    "ParseError": ErrorType.PARSE_FAILURE,
    "ExtractedPageValidationError": ErrorType.PARSE_FAILURE,
}


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


class DeadLetterTask(Task):  # type: ignore[misc]  # celery.Task has no type stubs
    """Celery base task: writes a replayable ``dead_letters`` row on
    definitive failure, instead of just logging and losing the work.

    Tasks using this base should pass ``url``, ``domain``, and ``job_id``
    as keyword arguments (not positional) when those are meaningful for
    them — that's the convention this hook reads to populate the
    `dead_letters` row's own `url`/`domain_id`/`job_id` columns; any task
    that doesn't use those kwarg names still gets a row, just with those
    three columns left null.
    """

    def on_failure(
        self,
        exc: BaseException,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        error_type = _ERROR_TYPE_BY_EXCEPTION_NAME.get(type(exc).__name__, ErrorType.WORKER_CRASH)

        with _session_factory()() as session:
            session.add(
                DeadLetter(
                    task_name=self.name,
                    payload={"args": list(args), "kwargs": kwargs},
                    url=kwargs.get("url"),
                    domain_id=kwargs.get("domain"),
                    job_id=kwargs.get("job_id"),
                    error_type=error_type,
                    error_message=str(exc),
                    traceback=str(einfo),
                    attempts=self.request.retries + 1,
                    status=DeadLetterStatus.OPEN,
                )
            )
            session.commit()

        super().on_failure(exc, task_id, args, kwargs, einfo)


def requeue(dead_letter_id: UUID) -> AsyncResult:
    """Replay a dead letter's original task from its stored payload alone,
    with the attempt counter reset (a fresh ``send_task`` dispatch starts
    at retry 0 regardless of how many attempts the original task made),
    and mark it requeued.

    Returns the new dispatch's ``AsyncResult`` so a caller (or a test) can
    wait on the replay actually completing, rather than only on it having
    been sent.
    """
    with _session_factory()() as session:
        dead_letter = session.get(DeadLetter, dead_letter_id)
        if dead_letter is None:
            raise ValueError(f"no dead letter with id {dead_letter_id}")

        task_args = dead_letter.payload.get("args", [])
        task_kwargs = dead_letter.payload.get("kwargs", {})

        async_result = app.send_task(dead_letter.task_name, args=task_args, kwargs=task_kwargs)

        dead_letter.status = DeadLetterStatus.REQUEUED
        session.commit()

    return async_result
