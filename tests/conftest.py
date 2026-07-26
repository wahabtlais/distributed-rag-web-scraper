"""Shared fixtures: settings, database, Redis (IMPLEMENTATION_PLAN.md §3.1).

Fixtures that touch real infrastructure (``engine``, ``redis_client``) are
only used by tests marked ``integration`` and require a reachable Postgres
and Redis — see ``docs/RUNBOOK.md`` for how to start them locally.
"""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ragcrawl.core.config import Settings, get_settings
from ragcrawl.core.db import bootstrap_schema, build_engine
from ragcrawl.core.models import Base

# Two independent reasons this must be 127.0.0.1, set here, at module level:
#
# 1. ``.env`` is written for in-container operation — ``DATABASE_URL``/
#    ``REDIS_URL`` point at the Docker Compose service hostnames
#    (``postgres``, ``redis``), which don't resolve from the host-side test
#    venv. Production code (Celery tasks' own session factories,
#    ``ragcrawl.frontier.*``, ``ragcrawl.indexing.embedder``) correctly reads
#    the real, cached ``get_settings()`` singleton directly, by design — a
#    deployed worker should read its real environment. Most of those call
#    sites call ``get_settings()`` fresh on every invocation, so a fixture
#    would be late enough to fix them. But ``ragcrawl.tasks.app`` builds its
#    Celery ``app`` object's broker/backend URL from ``settings.redis_url``
#    at MODULE IMPORT TIME (``app.py:12``) — baked in permanently the
#    instant any test file imports it, which happens during pytest's
#    *collection* phase, before any fixture (even a session-scoped autouse
#    one) ever runs. Only a plain module-level statement here, in the root
#    conftest — which pytest always imports before any test module in the
#    tree — runs early enough. Previously nothing did this globally: it
#    "worked" only when some test, by luck of collection order, called
#    ``get_settings()`` first while an ad hoc override happened to be in
#    effect, warming the process-wide ``lru_cache`` for every later caller
#    in the same session. Running a subset of tests in a different order
#    (e.g. ``tests/integration/tasks/`` alone) breaks that luck and surfaces
#    the real bug: ``sqlalchemy.exc.OperationalError: failed to resolve host
#    'postgres'`` / a Celery/kombu connection failure to ``redis``.
# 2. ``127.0.0.1``, not ``localhost``: on Windows, ``localhost`` resolves to
#    both ``::1`` and ``127.0.0.1``; when the IPv6 attempt isn't answered
#    (observed with Docker Desktop's port-forwarding), every connection pays
#    a multi-second failed-then-fallback tax — confirmed directly at 130s
#    vs 0.03s for one connection. Already documented in docs/RUNBOOK.md from
#    an earlier session; missed when these fixtures were first written
#    today, which is exactly why the whole investigation below happened.
os.environ["DATABASE_URL"] = "postgresql+psycopg://ragcrawl:postgres@127.0.0.1:5432/ragcrawl"
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/0"
get_settings.cache_clear()

pytest_plugins = ["celery.contrib.pytest"]


@pytest.fixture
def settings() -> Settings:
    """A ``Settings`` instance isolated from the developer's real environment."""
    return Settings(api_key="test-key", _env_file=None)


@pytest.fixture(scope="session")
def _session_engine() -> Iterator[Engine]:
    """Schema bootstrapped once per test session rather than once per test.

    A full ``create_all``/``drop_all`` cycle per test originally measured at
    ~130s each — that specific number turned out to be the ``localhost``
    IPv6/IPv4 tax above, paid on every fresh connection a per-test engine
    opened (confirmed by CPU sampling first: <10s of real CPU burned across
    an 11-minute run, almost all wait not computation — then isolated
    directly: 130s for ``localhost``, 0.03s for ``127.0.0.1``, identical
    query). With that fixed at the source, session-scoping the engine is no
    longer load-bearing for raw speed, but it's kept anyway: with dozens of
    integration test files, one bootstrap instead of dozens is still strictly
    less work, and it avoids re-running ``create_all``/``drop_all`` (DDL)
    around every single test. Isolation between tests is provided by
    truncating tables instead — see ``engine``.

    Deliberately does **not** ``drop_all`` at session end. A session-scoped
    Celery worker (``tests/integration/tasks/conftest.py``) processes tasks
    asynchronously in a background thread; a task still in flight when the
    last test function returns can outlive this fixture's teardown, and a
    ``drop_all`` racing against it produced a real, reproducible
    ``UndefinedTable: relation "dead_letters" does not exist`` when a
    straggling task tried to write after the tables were gone.
    ``bootstrap_schema`` is already idempotent (``IF NOT EXISTS``
    throughout), so leaving the schema in place is free for the next run
    and removes the race entirely rather than just narrowing it.
    """
    eng = build_engine(Settings(api_key="test-key", _env_file=None))
    bootstrap_schema(eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture
def engine(_session_engine: Engine) -> Iterator[Engine]:
    """The session-wide engine, truncated clean after every test."""
    try:
        yield _session_engine
    finally:
        table_names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        with _session_engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {table_names} RESTART IDENTITY CASCADE"))
