"""Integration tests for ragcrawl.tasks.dlq (IMPLEMENTATION_PLAN.md Task 2.9).

A real Celery worker thread executes these tasks, against real Postgres
and Redis (see docs/RUNBOOK.md).
"""

import time
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import DeadLetterStatus
from ragcrawl.core.models import CrawlJob, DeadLetter
from ragcrawl.tasks.app import app
from ragcrawl.tasks.dlq import DeadLetterTask, requeue

pytestmark = pytest.mark.integration

# Keyed by job_id, so each test controls its own task instance's behavior
# independently even though the task function itself is shared module state.
_SHOULD_FAIL: dict[str, bool] = {}


@app.task(bind=True, base=DeadLetterTask, max_retries=2, name="tests.dlq.flaky_task")
def _flaky_task(self, url: str, job_id: str) -> str:  # noqa: ANN001 - Celery `self`
    if _SHOULD_FAIL.get(job_id, True):
        raise self.retry(exc=ValueError("still broken"), countdown=0)
    return "ok"


# Registered once, at import time — NOT per-test via a fixture. app.amqp.router
# is a cached_property: it's computed on the *first* task dispatch anywhere in
# the process and never recomputed after. A per-test setup/teardown fixture
# mutating task_routes only works if this test file's own dispatch happens to
# be the first one in the whole session; if any other test (e.g.
# test_app.py's ping) dispatches first, the router caches without this route
# and no later mutation of task_routes ever takes effect again. Root-caused
# by proving it directly: adding a route after forcing the cached_property to
# resolve still routed to the default "celery" queue. Full writeup in
# docs/DECISIONS.md. Import-time registration is race-free against this
# because pytest collection (which imports every test module) always
# completes before any test — and therefore any dispatch — runs.
app.conf.task_routes["tests.dlq.flaky_task"] = {"queue": "q.fetch"}


def _seed_crawl_job(engine: Engine, job_id: str) -> None:
    # dead_letters.job_id has a foreign key to crawl_jobs.id — a dead
    # letter can't reference a job that was never actually created.
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(
            CrawlJob(id=uuid.UUID(job_id), name="dlq test job", seed_urls=["https://example.com/"])
        )
        session.commit()


def _wait_for_dead_letter(
    session_factory: sessionmaker[Session], job_id: str, timeout: float = 5.0
) -> DeadLetter:
    """Poll for a dead_letters row keyed by job_id.

    Celery marks a task's result FAILED (what AsyncResult.get() waits on)
    *before* calling on_failure() — see celery/app/trace.py. That means
    .get() raising is not proof the DeadLetterTask.on_failure() write has
    completed yet; a bounded poll here closes that real, confirmed race
    rather than assuming synchronous ordering that Celery doesn't provide.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            dead_letter = session.execute(
                select(DeadLetter).where(DeadLetter.job_id == uuid.UUID(job_id))
            ).scalar_one_or_none()
        if dead_letter is not None:
            return dead_letter
        time.sleep(0.1)
    raise AssertionError(f"no dead_letters row for job_id={job_id} within {timeout}s")


def test_task_that_always_fails_lands_in_dead_letters(
    engine: Engine, celery_session_worker
) -> None:
    job_id = str(uuid.uuid4())
    _seed_crawl_job(engine, job_id)
    _SHOULD_FAIL[job_id] = True

    result = _flaky_task.apply_async(kwargs={"url": "https://example.com/x", "job_id": job_id})
    # Narrowly typed on purpose: the task's own ValueError propagates once
    # retries are exhausted (confirmed by inspection of celery/app/task.py's
    # retry()). A broad `except Exception` here would also silently swallow
    # celery.exceptions.TimeoutError if the task never got consumed at all
    # (e.g. a worker/routing problem) — exactly the kind of masked failure
    # that makes a real bug look like "no dead_letters row" three lines later.
    with pytest.raises(ValueError, match="still broken"):
        result.get(timeout=10)

    session_factory = build_session_factory(engine)
    dead_letter = _wait_for_dead_letter(session_factory, job_id)

    assert dead_letter.task_name == "tests.dlq.flaky_task"
    assert dead_letter.url == "https://example.com/x"
    assert dead_letter.status == DeadLetterStatus.OPEN
    assert dead_letter.attempts == 3  # initial attempt + 2 retries
    assert dead_letter.payload == {
        "args": [],
        "kwargs": {"url": "https://example.com/x", "job_id": job_id},
    }


def test_requeue_replays_from_stored_payload_alone(engine: Engine, celery_session_worker) -> None:
    job_id = str(uuid.uuid4())
    _seed_crawl_job(engine, job_id)
    _SHOULD_FAIL[job_id] = True

    result = _flaky_task.apply_async(kwargs={"url": "https://example.com/y", "job_id": job_id})
    with pytest.raises(ValueError, match="still broken"):
        result.get(timeout=10)

    session_factory = build_session_factory(engine)
    dead_letter_id = _wait_for_dead_letter(session_factory, job_id).id

    # "Fix" the task between failure and requeue — this is what proves
    # replay genuinely re-executes the task rather than just re-reporting
    # the original failure.
    _SHOULD_FAIL[job_id] = False

    replay_result = requeue(dead_letter_id)

    assert replay_result.get(timeout=10) == "ok"

    with session_factory() as session:
        dead_letter = session.get(DeadLetter, dead_letter_id)
        assert dead_letter is not None
        assert dead_letter.status == DeadLetterStatus.REQUEUED
