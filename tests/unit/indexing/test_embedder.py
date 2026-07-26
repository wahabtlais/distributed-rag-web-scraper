"""Tests for ragcrawl.indexing.embedder (IMPLEMENTATION_PLAN.md Task 5.2).

Uses the real bge-small model (already cached locally) — no network
access happens per test, only the first call in the whole session pays a
one-time model-load cost, matching this file's location under
`tests/unit/` per the plan's own file list for Task 5.2.
"""

import pytest

from ragcrawl.core.config import get_settings
from ragcrawl.indexing.embedder import embed_passages, embed_query

pytestmark = pytest.mark.unit


def test_embedding_dimension_matches_settings() -> None:
    vectors = embed_passages(["hello world"])

    assert len(vectors[0]) == get_settings().embedding_dim == 384


def test_same_input_produces_an_identical_vector() -> None:
    a = embed_passages(["a deterministic test sentence"])[0]
    b = embed_passages(["a deterministic test sentence"])[0]

    assert a == b


def test_query_and_passage_embeddings_of_the_same_text_differ() -> None:
    text = "how do I reset my password"

    passage_vector = embed_passages([text])[0]
    query_vector = embed_query(text)

    assert passage_vector != query_vector


def test_batching_matches_single_item_results() -> None:
    texts = ["first passage", "second passage", "third passage"]

    batched = embed_passages(texts)
    singles = [embed_passages([text])[0] for text in texts]

    for batch_vector, single_vector in zip(batched, singles, strict=True):
        assert batch_vector == pytest.approx(single_vector, abs=1e-4)


def test_empty_input_returns_an_empty_list() -> None:
    assert embed_passages([]) == []
