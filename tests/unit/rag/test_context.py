"""Tests for ragcrawl.rag.context (IMPLEMENTATION_PLAN.md Task 6.4)."""

from datetime import UTC, datetime

import pytest

from ragcrawl.indexing.chunker import token_count
from ragcrawl.rag.context import assemble_context
from ragcrawl.rag.retrieval import RetrievedChunk

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _chunk(
    index: int, text: str, *, score: float, page_id: str = "page-1", chunk_index: int = 0
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"chunk-{index}",
        page_id=page_id,
        chunk_index=chunk_index,
        text=text,
        score=score,
        heading_path=None,
        domain="a.test",
        url="https://a.test/x",
        title="Title",
        version_no=1,
        crawled_at=_NOW,
    )


def test_budget_never_exceeded() -> None:
    long_sentence = "This is a reasonably long sentence used to consume token budget. " * 20
    chunks = [_chunk(i, long_sentence, score=1.0 - i * 0.01) for i in range(10)]

    result = assemble_context(chunks, token_budget=100)

    total = sum(token_count(block.text) for block in result)
    assert total <= 100
    assert len(result) < len(chunks)  # budget genuinely bound something


def test_overlap_between_adjacent_chunks_is_removed() -> None:
    first_text = "Alpha beta gamma delta epsilon zeta eta theta."
    overlap = "epsilon zeta eta theta."
    second_text = overlap + " Iota kappa lambda mu."
    chunks = [
        _chunk(0, first_text, score=0.9, chunk_index=0),
        _chunk(1, second_text, score=0.8, chunk_index=1),
    ]

    result = assemble_context(chunks, token_budget=3000)

    second_block = next(b for b in result if b.chunk_id == "chunk-1")
    assert overlap not in second_block.text
    assert "Iota kappa lambda mu." in second_block.text


def test_overlap_not_removed_for_non_adjacent_chunk_indices() -> None:
    first_text = "Alpha beta gamma delta epsilon zeta eta theta."
    overlap = "epsilon zeta eta theta."
    second_text = overlap + " Iota kappa lambda mu."
    chunks = [
        _chunk(0, first_text, score=0.9, chunk_index=0),
        _chunk(1, second_text, score=0.8, chunk_index=5),  # not actually adjacent
    ]

    result = assemble_context(chunks, token_budget=3000)

    second_block = next(b for b in result if b.chunk_id == "chunk-1")
    assert second_block.text == second_text


def test_numbering_is_contiguous_and_follows_score_order() -> None:
    chunks = [_chunk(i, f"text {i}", score=float(i)) for i in range(5)]

    result = assemble_context(chunks, token_budget=3000)

    assert [block.number for block in result] == [1, 2, 3, 4, 5]
    assert [block.chunk_id for block in result] == [
        "chunk-4",
        "chunk-3",
        "chunk-2",
        "chunk-1",
        "chunk-0",
    ]
