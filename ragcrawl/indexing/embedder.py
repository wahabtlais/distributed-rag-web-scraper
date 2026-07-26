"""bge-small embedding provider with asymmetric prefixes
(IMPLEMENTATION_PLAN.md Task 5.2, ARCHITECTURE.md §7.11).

Asymmetric: only queries get bge's instruction prefix; passages are
embedded as-is. Loaded once per process (Celery embed-worker) via the
usual lazy-singleton pattern.
"""

import json
from functools import lru_cache

import redis as redis_lib
from sentence_transformers import SentenceTransformer

from ragcrawl.core.config import get_settings
from ragcrawl.core.redis import build_redis

_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
_BATCH_SIZE = 32
_CACHE_KEY_PREFIX = "embed:"
_CACHE_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days


@lru_cache
def _model() -> SentenceTransformer:
    # SentenceTransformer.__init__ resolves its return type through a
    # loosely-typed internal factory, which mypy sees as returning Any.
    return SentenceTransformer(get_settings().embedding_model_name)  # type: ignore[no-any-return]


@lru_cache
def _redis() -> redis_lib.Redis:
    return build_redis(get_settings())


def embed_passages(texts: list[str]) -> list[list[float]]:
    """Passages are unprefixed — bge-small's own asymmetric convention."""
    if not texts:
        return []
    vectors = _model().encode(texts, batch_size=_BATCH_SIZE, normalize_embeddings=True)
    result = [vector.tolist() for vector in vectors]
    _assert_dimension(result)
    return result


def embed_query(text: str) -> list[float]:
    vector = _model().encode(_QUERY_PREFIX + text, normalize_embeddings=True)
    result = vector.tolist()
    _assert_dimension([result])
    return result


def embed_passages_cached(chunk_texts: dict[str, str]) -> dict[str, list[float]]:
    """``chunk_hash -> text`` in, ``chunk_hash -> vector`` out — a Redis
    cache keyed by ``chunk_hash`` so the same chunk is never re-embedded
    across runs (the reason ``chunk_hash`` exists at all,
    ARCHITECTURE.md §12.4)."""
    redis_client = _redis()
    results: dict[str, list[float]] = {}
    misses: list[str] = []
    miss_hashes: list[str] = []

    for chunk_hash, text in chunk_texts.items():
        cached = redis_client.get(f"{_CACHE_KEY_PREFIX}{chunk_hash}")
        if cached is not None:
            results[chunk_hash] = json.loads(cached)
        else:
            misses.append(text)
            miss_hashes.append(chunk_hash)

    if misses:
        vectors = embed_passages(misses)
        for chunk_hash, vector in zip(miss_hashes, vectors, strict=True):
            results[chunk_hash] = vector
            redis_client.set(
                f"{_CACHE_KEY_PREFIX}{chunk_hash}", json.dumps(vector), ex=_CACHE_TTL_SECONDS
            )

    return results


def _assert_dimension(vectors: list[list[float]]) -> None:
    expected = get_settings().embedding_dim
    assert all(len(vector) == expected for vector in vectors), (
        f"embedding dimension mismatch: expected {expected}"
    )
