"""Cross-encoder reranking (IMPLEMENTATION_PLAN.md Task 6.3,
ARCHITECTURE.md §13.2).

The cheapest available precision win: a cross-encoder scores the actual
(query, passage) pair jointly, rather than comparing independently-embedded
vectors — much more accurate than RRF order alone, at a cost that's only
affordable over the already-diversified top 12, not the raw top 30/60 from
retrieval. Toggleable via settings for the Phase 10 ablation, and degrades
to pass-through if the model fails to load (degradation ladder rung 3) —
a reranker outage must never turn into a 500.
"""

from dataclasses import replace
from functools import lru_cache
from typing import Any, Protocol

from ragcrawl.core.config import get_settings
from ragcrawl.rag.retrieval import RetrievedChunk

_TOP_N = 6


class _CrossEncoderLike(Protocol):
    def predict(self, pairs: list[tuple[str, str]]) -> Any: ...


@lru_cache
def _model() -> _CrossEncoderLike:
    from sentence_transformers import CrossEncoder

    return CrossEncoder(get_settings().reranker_model_name)  # type: ignore[no-any-return]


def rerank(
    query: str, chunks: list[RetrievedChunk], *, top_n: int = _TOP_N
) -> list[RetrievedChunk]:
    settings = get_settings()
    if not settings.reranker_enabled or not chunks:
        return chunks[:top_n]

    try:
        model = _model()
    except Exception:
        return chunks[:top_n]

    scores = model.predict([(query, chunk.text) for chunk in chunks])
    ranked = sorted(zip(chunks, scores, strict=True), key=lambda pair: pair[1], reverse=True)
    return [replace(chunk, score=float(score)) for chunk, score in ranked[:top_n]]
