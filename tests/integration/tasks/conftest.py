"""Shared Celery test-worker fixtures for tests/integration/tasks/.

Session-scoped, not function-scoped: celery.contrib.pytest's function-
scoped `celery_worker` fixture (a fresh WorkController started and torn
down per test) is unreliable across *multiple* test functions in one
pytest process — confirmed empirically while investigating suite slowness
(docs/DECISIONS.md has the full writeup). One worker for the whole
session, consuming every queue these tests need, avoids the repeated
start/stop cycle entirely.
"""

import pytest
import redis

from ragcrawl.tasks.app import app

_QUEUES = ("q.fetch", "q.render", "q.process", "q.embed", "q.dlq")


@pytest.fixture(scope="session", autouse=True)
def _purge_stale_broker_messages() -> None:
    """Redis-backed Celery queues are durable — a message left over from an
    earlier, unrelated test run (e.g. a task that retried and was never
    drained before the process exited) survives in Redis indefinitely and
    gets redelivered the next time a worker starts consuming these queues,
    long after the database rows it references have been truncated/dropped.
    Confirmed directly: a stale ``q.fetch``/``q.render``/``q.process``
    message from an earlier run in this same day's session caused a real
    ``ForeignKeyViolation`` on ``dead_letters.job_id`` here, referencing a
    ``crawl_jobs`` row that no longer existed. Purging these queues before
    ``celery_session_worker`` starts (session-scoped autouse fixtures run
    before other session-scoped fixtures requested by the same test) makes
    every task test start from a clean broker regardless of what an earlier,
    unrelated pytest invocation left behind — the same underlying failure
    mode as the durable-retry lesson already in docs/DECISIONS.md, recurring
    here across process boundaries rather than within one.
    """
    client = redis.Redis.from_url("redis://127.0.0.1:6379/0")  # not localhost — see docs/RUNBOOK.md
    try:
        client.delete(*_QUEUES)
    finally:
        client.close()


@pytest.fixture(scope="session")
def celery_session_app():
    return app  # use our real, fully-configured app — not celery's throwaway default


@pytest.fixture(scope="session")
def celery_worker_parameters():
    return {"queues": ("q.fetch", "q.render", "q.process"), "perform_ping_check": False}
