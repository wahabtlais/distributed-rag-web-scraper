"""Shared fixtures: settings, database, Redis (IMPLEMENTATION_PLAN.md §3.1).

Fixtures that touch real infrastructure (``engine``, ``redis_client``) are
only used by tests marked ``integration`` and require a reachable Postgres
and Redis — see ``docs/RUNBOOK.md`` for how to start them locally.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy.engine import Engine

from ragcrawl.core.config import Settings
from ragcrawl.core.db import bootstrap_schema, build_engine
from ragcrawl.core.models import Base

pytest_plugins = ["celery.contrib.pytest"]


@pytest.fixture
def settings() -> Settings:
    """A ``Settings`` instance isolated from the developer's real environment."""
    return Settings(api_key="test-key", _env_file=None)


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    """A sync engine against the test database, schema created and torn down per test."""
    eng = build_engine(settings)
    bootstrap_schema(eng)
    try:
        yield eng
    finally:
        Base.metadata.drop_all(eng)
        eng.dispose()
