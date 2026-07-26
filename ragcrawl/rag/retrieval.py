"""Hybrid vector + keyword retrieval with Reciprocal Rank Fusion
(IMPLEMENTATION_PLAN.md Task 6.1, ARCHITECTURE.md §13.2).

Vector KNN (HNSW, cosine) and keyword full-text search (``websearch_to_
tsquery`` + ``ts_rank_cd``) each rank up to k candidates in their own CTE;
Reciprocal Rank Fusion (``score = Σ 1/(rrf_k + rank)``) combines them —
all in one SQL statement, not two systems plus a Python-side fusion step.
Vector distances and ``ts_rank`` scores live on incomparable scales, so
fusing by *rank* rather than blending raw scores avoids a corpus-specific
tuning knob.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from ragcrawl.core.config import get_settings
from ragcrawl.indexing.embedder import embed_query

RetrievalMode = Literal["keyword", "semantic", "hybrid"]

_QUERY = """
WITH vector_ranked AS (
    SELECT chunks.id, ROW_NUMBER() OVER (
        ORDER BY chunks.embedding <=> (:query_vector)::vector
    ) AS rnk
    FROM chunks
    JOIN pages ON pages.id = chunks.page_id
    WHERE chunks.is_active = true
      AND ((:domain)::text IS NULL OR pages.domain_id = (:domain)::text)
      AND ((:job_id)::uuid IS NULL OR pages.job_id = (:job_id)::uuid)
    ORDER BY chunks.embedding <=> (:query_vector)::vector
    LIMIT :vector_k
),
keyword_ranked AS (
    SELECT chunks.id, ROW_NUMBER() OVER (
        ORDER BY ts_rank_cd(chunks.tsv, websearch_to_tsquery('english', :query_text)) DESC
    ) AS rnk
    FROM chunks
    JOIN pages ON pages.id = chunks.page_id
    WHERE chunks.is_active = true
      AND chunks.tsv @@ websearch_to_tsquery('english', :query_text)
      AND ((:domain)::text IS NULL OR pages.domain_id = (:domain)::text)
      AND ((:job_id)::uuid IS NULL OR pages.job_id = (:job_id)::uuid)
    ORDER BY ts_rank_cd(chunks.tsv, websearch_to_tsquery('english', :query_text)) DESC
    LIMIT :keyword_k
),
fused AS (
    SELECT id, SUM(1.0 / (:rrf_k + rnk)) AS score
    FROM (
        SELECT id, rnk FROM vector_ranked
        UNION ALL
        SELECT id, rnk FROM keyword_ranked
    ) combined
    GROUP BY id
)
SELECT
    chunks.id AS chunk_id,
    chunks.text AS text,
    chunks.chunk_index AS chunk_index,
    chunks.heading_path AS heading_path,
    chunks.page_id AS page_id,
    pages.domain_id AS domain,
    fused.score AS score,
    pages.url AS url,
    page_versions.title AS title,
    page_versions.version_no AS version_no,
    page_versions.fetched_at AS crawled_at
FROM fused
JOIN chunks ON chunks.id = fused.id
JOIN pages ON pages.id = chunks.page_id
JOIN page_versions ON page_versions.id = chunks.page_version_id
ORDER BY fused.score DESC
LIMIT :final_k
"""


@dataclass(frozen=True)
class RetrievalFilters:
    domain: str | None = None
    job_id: str | None = None


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    page_id: str
    chunk_index: int
    text: str
    score: float
    heading_path: str | None
    domain: str
    url: str
    title: str | None
    version_no: int
    crawled_at: datetime


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(repr(value) for value in vector) + "]"


def hybrid_search(
    session: Session,
    query_text: str,
    *,
    mode: RetrievalMode = "hybrid",
    filters: RetrievalFilters | None = None,
    k: int = 12,
) -> list[RetrievedChunk]:
    """Filters ``is_active = true`` on every path (Rule 25) — a retired
    chunk or one belonging to an inactive page version must never surface.
    """
    settings = get_settings()
    filters = filters or RetrievalFilters()

    vector_k = settings.retrieval_vector_k if mode in ("semantic", "hybrid") else 0
    keyword_k = settings.retrieval_keyword_k if mode in ("keyword", "hybrid") else 0
    # A dummy, correctly-dimensioned vector when vector search is disabled —
    # LIMIT 0 means it's never used for ranking, and this avoids paying for
    # a real embed_query() call on a pure keyword search.
    query_vector = embed_query(query_text) if vector_k > 0 else [0.0] * settings.embedding_dim

    rows = session.execute(
        text(_QUERY),
        {
            "query_vector": _vector_literal(query_vector),
            "query_text": query_text,
            "domain": filters.domain,
            "job_id": filters.job_id,
            "vector_k": vector_k,
            "keyword_k": keyword_k,
            "rrf_k": settings.retrieval_rrf_k,
            "final_k": k,
        },
    ).all()

    return [
        RetrievedChunk(
            chunk_id=str(row.chunk_id),
            page_id=str(row.page_id),
            chunk_index=row.chunk_index,
            text=row.text,
            # Postgres's SUM(...) comes back as a Decimal, not a float —
            # cast here so every downstream consumer (JSON-serialized
            # qa_traces.citations, arithmetic, comparisons) sees a plain
            # float regardless of whether reranking ever touches it.
            score=float(row.score),
            heading_path=row.heading_path,
            domain=row.domain,
            url=row.url,
            title=row.title,
            version_no=row.version_no,
            crawled_at=row.crawled_at,
        )
        for row in rows
    ]
