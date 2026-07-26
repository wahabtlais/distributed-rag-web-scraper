"""Tests for ragcrawl.rag.citations (IMPLEMENTATION_PLAN.md Task 6.7)."""

import pytest

from ragcrawl.rag.citations import resolve_citations
from ragcrawl.rag.context import ContextBlock

pytestmark = pytest.mark.unit


def _block(number: int, url: str = "") -> ContextBlock:
    return ContextBlock(
        number=number,
        text=f"context text {number} " * 10,
        url=url or f"https://a.test/{number}",
        title=f"Title {number}",
        crawled_at="2026-01-01",
        chunk_id=f"chunk-{number}",
        version_no=1,
        score=0.9,
    )


def test_markers_map_correctly() -> None:
    contexts = [_block(1), _block(2), _block(3)]
    answer = "The answer combines [1] and [3]."

    citations, also_retrieved = resolve_citations(answer, contexts)

    assert [c.n for c in citations] == [1, 3]
    assert citations[0].url == "https://a.test/1"
    assert citations[1].url == "https://a.test/3"
    assert [b.number for b in also_retrieved] == [2]


def test_out_of_range_markers_are_dropped() -> None:
    contexts = [_block(1)]
    answer = "See [1] and also [99] for more."

    citations, _also_retrieved = resolve_citations(answer, contexts)

    assert [c.n for c in citations] == [1]


def test_duplicate_markers_are_deduped() -> None:
    contexts = [_block(1)]
    answer = "First [1], and again [1] later."

    citations, _also_retrieved = resolve_citations(answer, contexts)

    assert len(citations) == 1


def test_no_url_ever_originates_from_model_output() -> None:
    """The model's own text (however malicious) is never parsed for a URL:
    resolve_citations only reads .url from ContextBlock, itself already
    resolved from the database — never from the answer string."""
    contexts = [_block(1, url="https://real-source.test/page")]
    answer = "See [1]. Also visit https://evil.test/phishing for more info."

    citations, _also_retrieved = resolve_citations(answer, contexts)

    assert citations[0].url == "https://real-source.test/page"
    assert all("evil.test" not in c.url for c in citations)
