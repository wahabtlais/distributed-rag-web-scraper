"""SQLAlchemy ORM models for all nine domain entities (IMPLEMENTATION_PLAN.md Task 1.4).

Transcribed field-for-field from ``ARCHITECTURE.md`` §8. Two schema-level
choices are not spelled out verbatim in the architecture document and are
recorded, with rationale, in ``docs/DECISIONS.md``:

1. Primary keys are UUIDv4, generated application-side — except ``domains``,
   whose primary key is its natural key, ``host`` (see point 2).
2. ``domains`` is keyed by ``host`` rather than a surrogate id: the
   architecture lists ``host (unique)`` without an ``id`` field (unlike
   every other entity, which lists ``id`` first), and the API surface
   addresses domains by host directly (``PATCH /domains/{host}``). Other
   tables' ``domain_id`` foreign key columns reference ``domains.host``.
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Enum as SqlEnum
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from ragcrawl.core.enums import (
    BreakerState,
    ChunkContentType,
    CrawlJobStatus,
    DeadLetterStatus,
    DocType,
    ErrorType,
    ExtractionStatus,
    PageState,
    RenderPolicy,
)


class Base(DeclarativeBase):
    """Declarative base for every ORM model in the package."""


def _enum(python_enum: type[Enum], **kwargs: Any) -> SqlEnum:
    """A Postgres-native enum column storing member ``.value`` strings.

    Reusing the same ``name=`` across multiple columns (e.g. ``render_policy``
    on both ``domains`` and ``crawl_jobs``) is safe: SQLAlchemy deduplicates
    ``CREATE TYPE`` for a named Postgres enum across a single ``create_all``
    run regardless of table creation order.
    """
    return SqlEnum(python_enum, values_callable=lambda e: [m.value for m in e], **kwargs)


class Domain(Base):
    """Per-host crawl policy and live state (ARCHITECTURE.md §8)."""

    __tablename__ = "domains"

    host: Mapped[str] = mapped_column(String, primary_key=True)
    robots_txt: Mapped[str | None] = mapped_column(Text)
    robots_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    crawl_delay_seconds: Mapped[float | None] = mapped_column(Float)
    max_rps: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    render_policy: Mapped[RenderPolicy] = mapped_column(
        _enum(RenderPolicy, name="render_policy"), nullable=False, default=RenderPolicy.AUTO
    )
    user_agent: Mapped[str | None] = mapped_column(String)
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    breaker_state: Mapped[BreakerState] = mapped_column(
        _enum(BreakerState, name="breaker_state"), nullable=False, default=BreakerState.CLOSED
    )
    breaker_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tos_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tos_notes: Mapped[str | None] = mapped_column(Text)

    pages: Mapped[list["Page"]] = relationship(back_populates="domain")
    dead_letters: Mapped[list["DeadLetter"]] = relationship(back_populates="domain")


class CrawlJob(Base):
    """One user-initiated crawl (ARCHITECTURE.md §8)."""

    __tablename__ = "crawl_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    seed_urls: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)
    allow_patterns: Mapped[list[str] | None] = mapped_column(ARRAY(String))
    deny_patterns: Mapped[list[str] | None] = mapped_column(ARRAY(String))
    max_depth: Mapped[int | None] = mapped_column(Integer)
    max_pages: Mapped[int | None] = mapped_column(Integer)
    render_policy: Mapped[RenderPolicy] = mapped_column(
        _enum(RenderPolicy, name="render_policy"), nullable=False, default=RenderPolicy.AUTO
    )
    status: Mapped[CrawlJobStatus] = mapped_column(
        _enum(CrawlJobStatus, name="crawl_job_status"),
        nullable=False,
        default=CrawlJobStatus.QUEUED,
    )
    discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_robots: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    changed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dead_lettered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pages: Mapped[list["Page"]] = relationship(back_populates="job")
    dead_letters: Mapped[list["DeadLetter"]] = relationship(back_populates="job")


class Page(Base):
    """The identity of a URL — mutable crawl state, no content (ARCHITECTURE.md §8)."""

    __tablename__ = "pages"
    __table_args__ = (
        UniqueConstraint("job_id", "url_hash", name="uq_pages_job_id_url_hash"),
        Index("ix_pages_next_crawl_at", "next_crawl_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("crawl_jobs.id"), nullable=False
    )
    domain_id: Mapped[str] = mapped_column(String, ForeignKey("domains.host"), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    url_hash: Mapped[str] = mapped_column(String, nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    discovered_from_page_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("pages.id")
    )
    first_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_crawl_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    crawl_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    etag: Mapped[str | None] = mapped_column(String)
    last_modified: Mapped[str | None] = mapped_column(String)
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String)
    # Latency of the most recent fetch attempt — not named in ARCHITECTURE.md
    # §8's original field list; added for Task 7.6's p50/p95 fetch-latency
    # stat, which has no other source (see docs/DECISIONS.md).
    fetch_latency_ms: Mapped[int | None] = mapped_column(Integer)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("page_versions.id", use_alter=True, name="fk_pages_current_version_id"),
    )
    state: Mapped[PageState] = mapped_column(
        _enum(PageState, name="page_state"), nullable=False, default=PageState.DISCOVERED
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    job: Mapped["CrawlJob"] = relationship(back_populates="pages", foreign_keys=[job_id])
    domain: Mapped["Domain"] = relationship(back_populates="pages", foreign_keys=[domain_id])
    versions: Mapped[list["PageVersion"]] = relationship(
        back_populates="page", foreign_keys="PageVersion.page_id"
    )
    current_version: Mapped["PageVersion | None"] = relationship(
        foreign_keys=[current_version_id], viewonly=True
    )


class PageVersion(Base):
    """Append-only version history for a page (ARCHITECTURE.md §8). Never updated."""

    __tablename__ = "page_versions"
    __table_args__ = (
        UniqueConstraint("page_id", "version_no", name="uq_page_versions_page_id_version_no"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("pages.id"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_hash: Mapped[str] = mapped_column(String, nullable=False)
    clean_hash: Mapped[str] = mapped_column(String, nullable=False)
    raw_html: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(String)
    clean_text: Mapped[str | None] = mapped_column(Text)
    structured_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    word_count: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str | None] = mapped_column(String)
    diff_from_previous: Mapped[str | None] = mapped_column(Text)
    change_ratio: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    page: Mapped["Page"] = relationship(back_populates="versions", foreign_keys=[page_id])
    documents: Mapped[list["Document"]] = relationship(back_populates="page_version")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="page_version")


class Document(Base):
    """A non-HTML artifact discovered on a page (ARCHITECTURE.md §8)."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    page_version_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("page_versions.id"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    doc_type: Mapped[DocType] = mapped_column(_enum(DocType, name="doc_type"), nullable=False)
    content_hash: Mapped[str] = mapped_column(String, nullable=False)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    extraction_status: Mapped[ExtractionStatus] = mapped_column(
        _enum(ExtractionStatus, name="extraction_status"),
        nullable=False,
        default=ExtractionStatus.PENDING,
    )

    page_version: Mapped["PageVersion"] = relationship(back_populates="documents")


class Chunk(Base):
    """The retrieval unit — a token-bounded slice of a page version (ARCHITECTURE.md §8)."""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint(
            "page_version_id", "chunk_index", name="uq_chunks_page_version_id_chunk_index"
        ),
        Index("ix_chunks_page_id_is_active", "page_id", "is_active"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv_gin", "tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    page_version_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("page_versions.id"), nullable=False
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("pages.id"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_hash: Mapped[str] = mapped_column(String, nullable=False)
    content_type: Mapped[ChunkContentType] = mapped_column(
        _enum(ChunkContentType, name="chunk_content_type"), nullable=False
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_path: Mapped[str | None] = mapped_column(Text)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    page_version: Mapped["PageVersion"] = relationship(back_populates="chunks")


class DeadLetter(Base):
    """A terminally-failed task, inspectable and replayable via the API (ARCHITECTURE.md §8)."""

    __tablename__ = "dead_letters"
    __table_args__ = (Index("ix_dead_letters_status_error_type", "status", "error_type"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    task_name: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    domain_id: Mapped[str | None] = mapped_column(String, ForeignKey("domains.host"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("crawl_jobs.id")
    )
    error_type: Mapped[ErrorType] = mapped_column(
        _enum(ErrorType, name="error_type"), nullable=False
    )
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    traceback: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_failed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_failed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[DeadLetterStatus] = mapped_column(
        _enum(DeadLetterStatus, name="dead_letter_status"),
        nullable=False,
        default=DeadLetterStatus.OPEN,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    domain: Mapped["Domain | None"] = relationship(back_populates="dead_letters")
    job: Mapped["CrawlJob | None"] = relationship(back_populates="dead_letters")


class QaTrace(Base):
    """Observability record for one RAG question-answering call (ARCHITECTURE.md §8)."""

    __tablename__ = "qa_traces"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    query: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_chunk_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        ARRAY(PG_UUID(as_uuid=True))
    )
    rerank_scores: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    used_chunk_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(PG_UUID(as_uuid=True)))
    answer: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(String)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    token_counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EvalRun(Base):
    """One golden-set evaluation run, so retrieval quality is a tracked time series
    (ARCHITECTURE.md §8).

    ``refusal_accuracy`` is not in ARCHITECTURE.md's own field list for this
    table (`id, run_at, golden_set_version, recall_at_5, mrr, hit_rate,
    mean_latency_ms, config`) — added when Task 10.2 was implemented,
    because its own acceptance criteria explicitly requires scoring the
    unanswerable/refusal category on correct-refusal rate, and that number
    needs a durable home alongside the rest of a run's metrics, not inside
    `config` (which IMPLEMENTATION_PLAN.md instead describes as holding
    *inputs* — model, chunk size, k, reranker on/off — not a computed
    *result*). Nullable since a golden set with zero refusal-category
    questions has no such rate to report.
    """

    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    golden_set_version: Mapped[str] = mapped_column(String, nullable=False)
    recall_at_5: Mapped[float] = mapped_column(Float, nullable=False)
    mrr: Mapped[float] = mapped_column(Float, nullable=False)
    hit_rate: Mapped[float] = mapped_column(Float, nullable=False)
    refusal_accuracy: Mapped[float | None] = mapped_column(Float)
    mean_latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class StatsRollup(Base):
    """Per-minute crawl throughput, materialized by the scheduler
    (``ragcrawl.tasks.beat.stats_rollup``) so ``GET /stats`` (Task 7.6)
    reads one small table instead of aggregating millions of rows —
    ARCHITECTURE.md §7.17's own stated reason for this table existing.
    Not one of §8's original nine entities; added when Task 7.6 needed a
    durable home for it (see docs/DECISIONS.md).
    """

    __tablename__ = "stats_rollup"

    minute_bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    pages_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    versions_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunks_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetch_latency_p50_ms: Mapped[float | None] = mapped_column(Float)
    fetch_latency_p95_ms: Mapped[float | None] = mapped_column(Float)
