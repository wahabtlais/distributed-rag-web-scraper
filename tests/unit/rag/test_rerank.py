"""Tests for ragcrawl.rag.rerank (IMPLEMENTATION_PLAN.md Task 6.3). The
real cross-encoder model is never loaded here — ``_model`` is monkeypatched
throughout, so these tests are fast and need no network access."""

from datetime import UTC, datetime
from typing import Any

import pytest

import ragcrawl.rag.rerank as rerank_module
from ragcrawl.core.config import get_settings
from ragcrawl.rag.retrieval import RetrievedChunk

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _chunk(index: int, text: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"chunk-{index}",
        page_id=f"page-{index}",
        chunk_index=0,
        text=text,
        score=0.5,
        heading_path=None,
        domain="a.test",
        url="https://a.test/x",
        title=None,
        version_no=1,
        crawled_at=_NOW,
    )


class _FakeCrossEncoder:
    def __init__(self, score_by_text: dict[str, float]) -> None:
        self._score_by_text = score_by_text

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        return [self._score_by_text[passage] for _query, passage in pairs]


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> Any:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_clearly_relevant_passage_outranks_marginally_relevant_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunks = [_chunk(0, "marginally relevant"), _chunk(1, "clearly relevant")]
    fake = _FakeCrossEncoder({"marginally relevant": 0.1, "clearly relevant": 0.9})
    monkeypatch.setattr(rerank_module, "_model", lambda: fake)

    result = rerank_module.rerank("query", chunks, top_n=2)

    assert [c.text for c in result] == ["clearly relevant", "marginally relevant"]
    assert result[0].score == 0.9


def test_disabled_mode_preserves_input_order(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks = [_chunk(0, "first"), _chunk(1, "second"), _chunk(2, "third")]
    monkeypatch.setenv("RERANKER_ENABLED", "false")
    get_settings.cache_clear()

    result = rerank_module.rerank("query", chunks, top_n=2)

    assert [c.text for c in result] == ["first", "second"]


def test_load_failure_falls_through_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks = [_chunk(0, "first"), _chunk(1, "second")]

    def _boom() -> None:
        raise OSError("model download failed")

    monkeypatch.setattr(rerank_module, "_model", _boom)

    result = rerank_module.rerank("query", chunks, top_n=2)

    assert [c.text for c in result] == ["first", "second"]
