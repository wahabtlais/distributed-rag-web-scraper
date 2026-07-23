"""Tests for ragcrawl.core.logging (IMPLEMENTATION_PLAN.md Task 1.2)."""

import asyncio
import json
from collections.abc import Iterator

import pytest
import structlog

from ragcrawl.core.config import Settings
from ragcrawl.core.logging import bind_trace, configure_logging, get_trace_id, new_trace_id

pytestmark = pytest.mark.unit


@pytest.fixture
def json_settings() -> Settings:
    return Settings(api_key="test-key", log_format="json", log_level="INFO", _env_file=None)


@pytest.fixture(autouse=True)
def _clear_trace_context() -> Iterator[None]:
    yield
    structlog.contextvars.clear_contextvars()


def test_new_trace_id_generates_unique_hex_ids() -> None:
    first, second = new_trace_id(), new_trace_id()

    assert first != second
    assert all(c in "0123456789abcdef" for c in first)


def test_emitted_record_contains_trace_id(
    json_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(json_settings)
    bind_trace("trace-abc123")
    logger = structlog.get_logger("test")

    logger.info("hello")

    record = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert record["trace_id"] == "trace-abc123"
    assert record["event"] == "hello"
    assert record["level"] == "info"


def test_bind_trace_generates_an_id_when_none_given(json_settings: Settings) -> None:
    configure_logging(json_settings)

    bound = bind_trace()

    assert bound == get_trace_id()


async def test_context_isolation_between_async_tasks(json_settings: Settings) -> None:
    configure_logging(json_settings)
    results: dict[str, str | None] = {}

    async def bind_and_record(name: str, trace_id: str) -> None:
        bind_trace(trace_id)
        await asyncio.sleep(0.01)
        results[name] = get_trace_id()

    await asyncio.gather(
        bind_and_record("a", "trace-a"),
        bind_and_record("b", "trace-b"),
    )

    assert results == {"a": "trace-a", "b": "trace-b"}
