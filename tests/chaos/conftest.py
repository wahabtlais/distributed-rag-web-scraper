"""Shared Celery test-worker fixtures for tests/chaos/ that dispatch real
tasks against an in-process worker (unlike test_worker_crash.py, which
drives real Docker Compose containers instead). Identical to
tests/integration/tasks/conftest.py's own fixtures of the same names —
duplicated rather than shared because pytest resolves `celery_session_app`/
`celery_worker_parameters` from the conftest.py in (or above) the test's
own directory, and tests/chaos/ is a sibling of tests/integration/tasks/,
not a descendant of it. Without this file, `celery_session_worker` here
would silently fall back to pytest-celery's own default, throwaway Celery
app — not `ragcrawl.tasks.app.app` — so a real task dispatched to the real
app would never be consumed by "the" worker a test thinks it started.
"""

import pytest
import redis

from ragcrawl.tasks.app import app

_QUEUES = ("q.fetch", "q.render", "q.process", "q.embed", "q.dlq")


@pytest.fixture(scope="session", autouse=True)
def _purge_stale_broker_messages() -> None:
    client = redis.Redis.from_url("redis://127.0.0.1:6379/0")  # not localhost — see docs/RUNBOOK.md
    try:
        client.delete(*_QUEUES)
    finally:
        client.close()


@pytest.fixture(scope="session")
def celery_session_app():
    return app


@pytest.fixture(scope="session")
def celery_worker_parameters():
    return {"queues": _QUEUES, "perform_ping_check": False}
