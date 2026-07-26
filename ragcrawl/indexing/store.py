"""``VectorStore`` Protocol and pgvector implementation
(IMPLEMENTATION_PLAN.md Task 5.4, ARCHITECTURE.md §7.4).

The Protocol exists to keep a Qdrant migration path open without adding
it now — ``PgVectorStore`` is the only implementation today. Every
search path filters ``is_active = true`` (Rule 25): retrieval must never
surface a retired chunk or one belonging to an inactive page version.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import Select, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ragcrawl.core.enums import ChunkContentType
from ragcrawl.core.models import Chunk, Page


@dataclass(frozen=True)
class ChunkUpsert:
    id: uuid.UUID
    page_version_id: uuid.UUID
    page_id: uuid.UUID
    chunk_index: int
    chunk_hash: str
    content_type: ChunkContentType
    text: str
    token_count: int
    embedding: list[float]
    heading_path: str | None = None
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True)
class SearchFilters:
    domain: str | None = None
    page_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    content_type: ChunkContentType | None = None


@dataclass(frozen=True)
class SearchResult:
    chunk_id: uuid.UUID
    page_id: uuid.UUID
    text: str
    score: float
    heading_path: str | None


class VectorStore(Protocol):
    def upsert(self, chunks: list[ChunkUpsert]) -> None: ...
    def search(
        self, vector: list[float], k: int, filters: SearchFilters | None = None
    ) -> list[SearchResult]: ...
    def retire(self, chunk_ids: list[uuid.UUID]) -> None: ...
    def count(self, filters: SearchFilters | None = None) -> int: ...


class PgVectorStore:
    """pgvector-backed ``VectorStore`` — cosine distance, HNSW-indexed
    (``ix_chunks_embedding_hnsw``, Task 1.4)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(self, chunks: list[ChunkUpsert]) -> None:
        """Batch upsert via a single ``INSERT ... ON CONFLICT DO UPDATE``
        statement (executed with the whole row list at once, not one
        round trip per chunk)."""
        if not chunks:
            return
        rows = [
            {
                "id": c.id,
                "page_version_id": c.page_version_id,
                "page_id": c.page_id,
                "chunk_index": c.chunk_index,
                "chunk_hash": c.chunk_hash,
                "content_type": c.content_type,
                "text": c.text,
                "token_count": c.token_count,
                "heading_path": c.heading_path,
                "char_start": c.char_start,
                "char_end": c.char_end,
                "embedding": c.embedding,
                "is_active": True,
            }
            for c in chunks
        ]
        stmt = pg_insert(Chunk).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={
                "text": stmt.excluded.text,
                "embedding": stmt.excluded.embedding,
                "token_count": stmt.excluded.token_count,
                "heading_path": stmt.excluded.heading_path,
                "char_start": stmt.excluded.char_start,
                "char_end": stmt.excluded.char_end,
                "is_active": stmt.excluded.is_active,
            },
        )
        self._session.execute(stmt)

    def search(
        self,
        vector: list[float],
        k: int,
        filters: SearchFilters | None = None,
        ef_search: int | None = None,
    ) -> list[SearchResult]:
        """``ef_search`` (Settings.hnsw_ef_search in production) trades HNSW
        recall for latency at query time. Applied via ``SET LOCAL`` — scoped
        to this transaction only, so a pooled connection never leaks the
        setting to the next caller. Postgres's ``SET`` grammar takes a
        literal, not a bind parameter, hence the validated int interpolation
        rather than a parameterized query.
        """
        if ef_search is not None:
            if ef_search < 1:
                raise ValueError(f"ef_search must be positive, got {ef_search}")
            self._session.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef_search)}"))

        distance = Chunk.embedding.cosine_distance(vector)
        stmt = select(Chunk, distance.label("distance")).where(Chunk.is_active.is_(True))
        stmt = _apply_filters(stmt, filters)
        stmt = stmt.order_by(distance).limit(k)

        return [
            SearchResult(
                chunk_id=chunk.id,
                page_id=chunk.page_id,
                text=chunk.text,
                score=1.0 - distance_value,
                heading_path=chunk.heading_path,
            )
            for chunk, distance_value in self._session.execute(stmt).all()
        ]

    def retire(self, chunk_ids: list[uuid.UUID]) -> None:
        if not chunk_ids:
            return
        self._session.execute(update(Chunk).where(Chunk.id.in_(chunk_ids)).values(is_active=False))

    def count(self, filters: SearchFilters | None = None) -> int:
        stmt = select(func.count()).select_from(Chunk).where(Chunk.is_active.is_(True))
        stmt = _apply_filters(stmt, filters)
        return self._session.execute(stmt).scalar_one()


def _apply_filters[S: Select[Any]](stmt: S, filters: SearchFilters | None) -> S:
    if filters is None:
        return stmt
    if filters.page_id is not None:
        stmt = stmt.where(Chunk.page_id == filters.page_id)
    if filters.content_type is not None:
        stmt = stmt.where(Chunk.content_type == filters.content_type)
    if filters.domain is not None or filters.job_id is not None:
        stmt = stmt.join(Page, Chunk.page_id == Page.id)
        if filters.domain is not None:
            stmt = stmt.where(Page.domain_id == filters.domain)
        if filters.job_id is not None:
            stmt = stmt.where(Page.job_id == filters.job_id)
    return stmt
