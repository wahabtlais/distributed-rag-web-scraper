"""Integration test for ragcrawl.indexing.embedder's Redis cache
(IMPLEMENTATION_PLAN.md Task 5.2) — real Redis, real model.
"""

import uuid

import pytest

from ragcrawl.indexing.embedder import embed_passages_cached

pytestmark = pytest.mark.integration


def test_cache_hit_avoids_a_second_model_call(monkeypatch: pytest.MonkeyPatch) -> None:
    chunk_hash = uuid.uuid4().hex
    first = embed_passages_cached({chunk_hash: "some passage text"})

    calls = []
    import ragcrawl.indexing.embedder as embedder_module

    real_embed_passages = embedder_module.embed_passages
    monkeypatch.setattr(
        embedder_module,
        "embed_passages",
        lambda texts: calls.append(texts) or real_embed_passages(texts),
    )

    second = embed_passages_cached({chunk_hash: "some passage text"})

    assert second[chunk_hash] == first[chunk_hash]
    assert calls == []  # cache hit — the (patched) embedder was never called
