"""Shared fixtures for the E2E suite (IMPLEMENTATION_PLAN.md Task 9.1/9.2).

A session-scoped Celery worker consumes every queue the full pipeline
needs (fetch -> render -> process -> embed), the same "one worker for the
whole session" pattern already used in
``tests/integration/tasks/conftest.py`` and justified there (a fresh
worker per test is unreliable across multiple test functions in one
process — confirmed while investigating suite slowness, see
docs/DECISIONS.md).
"""

from collections.abc import Iterator

import httpx
import pytest
import redis

from ragcrawl.core.config import get_settings
from ragcrawl.tasks.app import app
from tests.fixtures.generate_site import generate

FIXTURE_SITE_BASE_URL = "http://127.0.0.1:8090"
_QUEUES = ("q.fetch", "q.render", "q.process", "q.embed", "q.dlq")


@pytest.fixture(autouse=True)
def _use_local_ollama(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """``.env``'s ``OLLAMA_BASE_URL`` points at the Compose service name
    (``http://ollama:11434``), which doesn't resolve from the host-side
    test venv — same class of issue as ``DATABASE_URL``/``REDIS_URL``
    (docs/RUNBOOK.md), here for the LLM fallback provider instead. Same
    fixture already used by ``tests/integration/rag/test_engine.py``, using
    ``127.0.0.1`` rather than that file's ``localhost`` per this session's
    own established convention (the Windows IPv6-vs-IPv4 connection tax)."""
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def _purge_stale_broker_messages() -> None:
    """See tests/integration/tasks/conftest.py's identical fixture for why
    this matters — a message left over from an unrelated earlier run would
    otherwise be redelivered against this session's (different) database
    rows."""
    client = redis.Redis.from_url("redis://127.0.0.1:6379/0")  # not localhost — see RUNBOOK.md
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


@pytest.fixture(scope="session")
def fixture_site() -> str:
    """Regenerates the static site and confirms the nginx container
    (``docker compose -f docker-compose.yml -f docker-compose.test.yml
    --profile test up -d fixture-site``) is actually serving it — skips
    with a clear message rather than failing confusingly otherwise."""
    generate()
    try:
        response = httpx.get(f"{FIXTURE_SITE_BASE_URL}/robots.txt", timeout=5.0)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        pytest.skip(
            f"Fixture site not reachable at {FIXTURE_SITE_BASE_URL}: {exc}. Start it with "
            "`docker compose -f docker-compose.yml -f docker-compose.test.yml "
            "--profile test up -d fixture-site` (see docs/RUNBOOK.md)."
        )
    return FIXTURE_SITE_BASE_URL
