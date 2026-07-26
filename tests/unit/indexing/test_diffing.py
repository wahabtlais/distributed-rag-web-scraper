"""Tests for ragcrawl.indexing.diffing (IMPLEMENTATION_PLAN.md Task 5.3).

``embed_passages`` is monkeypatched throughout — this file is about the
diff *logic* (what gets reused/embedded/retired and how many embed calls
happen), not the embedder's own correctness (Task 5.2 already covers that).
"""

import pytest

import ragcrawl.indexing.diffing as diffing_module
from ragcrawl.indexing.diffing import diff_and_embed

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fake_embedder(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_embed_passages(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[float(len(text))] for text in texts]

    monkeypatch.setattr(diffing_module, "embed_passages", fake_embed_passages)
    return calls


def test_first_version_embeds_every_chunk(_fake_embedder: list[list[str]]) -> None:
    new_chunks = [(f"h{i}", f"text {i}") for i in range(5)]

    result = diff_and_embed(previous_hashes=[], new_chunks=new_chunks)

    assert result.embedded_count == 5
    assert result.reused_count == 0
    assert result.retired_count == 0
    assert all(c.vector is not None for c in result.chunks)
    assert len(_fake_embedder) == 1  # one batched call, not 5


def test_one_edited_paragraph_in_a_forty_chunk_page_produces_exactly_one_embed_call(
    _fake_embedder: list[list[str]],
) -> None:
    previous_hashes = [f"h{i}" for i in range(40)]
    new_chunks = [(f"h{i}", f"text {i}") for i in range(40)]
    new_chunks[17] = ("h17-edited", "edited paragraph text")  # exactly one changed chunk

    result = diff_and_embed(previous_hashes=previous_hashes, new_chunks=new_chunks)

    assert result.embedded_count == 1
    assert result.reused_count == 39
    assert len(_fake_embedder) == 1
    assert _fake_embedder[0] == ["edited paragraph text"]


def test_reordering_reuses_a_moved_but_unchanged_chunk(_fake_embedder: list[list[str]]) -> None:
    previous_hashes = ["h1", "h2", "h3"]
    new_chunks = [("h3", "text 3"), ("h1", "text 1"), ("h2", "text 2")]  # reordered, not edited

    result = diff_and_embed(previous_hashes=previous_hashes, new_chunks=new_chunks)

    assert result.embedded_count == 0
    assert result.reused_count == 3
    assert len(_fake_embedder) == 0  # no embed call needed at all


def test_a_removed_chunk_is_retired() -> None:
    previous_hashes = ["h1", "h2", "h3"]
    new_chunks = [("h1", "text 1"), ("h2", "text 2")]  # h3 no longer present

    result = diff_and_embed(previous_hashes=previous_hashes, new_chunks=new_chunks)

    assert result.retired_hashes == ["h3"]
    assert result.retired_count == 1


def test_reused_chunks_have_no_vector_the_caller_must_copy_the_previous_one() -> None:
    result = diff_and_embed(previous_hashes=["h1"], new_chunks=[("h1", "unchanged text")])

    assert result.chunks[0].reused is True
    assert result.chunks[0].vector is None
