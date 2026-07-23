"""Integration tests for ragcrawl.core.db and ragcrawl.core.redis (Task 1.3).

Requires a reachable Postgres and Redis (see docs/RUNBOOK.md).
"""

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

from ragcrawl.core.config import Settings
from ragcrawl.core.db import build_engine, build_session_factory, ping, session_scope
from ragcrawl.core.models import Domain
from ragcrawl.core.redis import build_redis
from ragcrawl.core.redis import ping as redis_ping

pytestmark = pytest.mark.integration


class _BoomError(Exception):
    pass


def test_db_ping_succeeds(settings: Settings) -> None:
    engine = build_engine(settings)
    try:
        assert ping(engine) is True
    finally:
        engine.dispose()


def test_redis_ping_succeeds(settings: Settings) -> None:
    client = build_redis(settings)
    try:
        assert redis_ping(client) is True
    finally:
        client.close()


def test_session_scope_rolls_back_on_exception(engine: Engine) -> None:
    session_factory = build_session_factory(engine)

    with pytest.raises(_BoomError), session_scope(session_factory) as session:
        session.add(Domain(host="rollback-example.test"))
        session.flush()
        raise _BoomError

    with session_scope(session_factory) as session:
        result = session.execute(
            select(Domain).where(Domain.host == "rollback-example.test")
        ).scalar_one_or_none()
        assert result is None


def test_session_scope_commits_on_success(engine: Engine) -> None:
    session_factory = build_session_factory(engine)

    with session_scope(session_factory) as session:
        session.add(Domain(host="commit-example.test"))

    with session_scope(session_factory) as session:
        result = session.execute(
            select(Domain).where(Domain.host == "commit-example.test")
        ).scalar_one_or_none()
        assert result is not None
