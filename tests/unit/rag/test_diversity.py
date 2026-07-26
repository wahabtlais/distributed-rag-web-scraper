"""Tests for ragcrawl.rag.diversity (IMPLEMENTATION_PLAN.md Task 6.2)."""

from datetime import UTC, datetime

import pytest

from ragcrawl.rag.diversity import apply_diversity_cap
from ragcrawl.rag.retrieval import RetrievedChunk

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _chunk(index: int, *, domain: str, page_id: str, score: float | None = None) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"chunk-{index}",
        page_id=page_id,
        chunk_index=0,
        text=f"text {index}",
        score=score if score is not None else 1.0 - index * 0.01,
        heading_path=None,
        domain=domain,
        url=f"https://{domain}/{page_id}",
        title=None,
        version_no=1,
        crawled_at=_NOW,
    )


def test_single_dominant_domain_is_capped() -> None:
    chunks = [_chunk(i, domain="a.test", page_id=f"page-{i}") for i in range(10)]

    result = apply_diversity_cap(chunks, max_per_domain=3, max_per_page=2, top_n=12)

    assert len(result) == 3


def test_thirty_candidates_all_from_one_page_yields_exactly_two() -> None:
    chunks = [_chunk(i, domain="a.test", page_id="same-page") for i in range(30)]

    result = apply_diversity_cap(chunks, max_per_domain=3, max_per_page=2, top_n=12)

    assert len(result) == 2


def test_ordering_is_preserved() -> None:
    chunks = [_chunk(i, domain=f"domain-{i}.test", page_id=f"page-{i}") for i in range(5)]

    result = apply_diversity_cap(chunks, max_per_domain=3, max_per_page=2, top_n=12)

    assert [c.chunk_id for c in result] == [c.chunk_id for c in chunks]


def test_cap_not_applied_when_unnecessary() -> None:
    chunks = [_chunk(i, domain=f"domain-{i}.test", page_id=f"page-{i}") for i in range(5)]

    result = apply_diversity_cap(chunks, max_per_domain=3, max_per_page=2, top_n=12)

    assert len(result) == 5
    assert result == chunks


def test_top_n_limits_the_final_count_even_without_cap_pressure() -> None:
    chunks = [_chunk(i, domain=f"domain-{i}.test", page_id=f"page-{i}") for i in range(20)]

    result = apply_diversity_cap(chunks, max_per_domain=3, max_per_page=2, top_n=12)

    assert len(result) == 12
