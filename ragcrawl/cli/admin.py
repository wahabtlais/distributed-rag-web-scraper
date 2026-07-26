"""Operator admin commands (IMPLEMENTATION_PLAN.md Task 1.5, Task 5.5, Task 5.7)."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.engine import Engine

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import (
    bootstrap_schema,
    build_engine,
    build_session_factory,
    drop_vector_index,
    rebuild_vector_index,
)
from ragcrawl.core.models import Page, PageVersion
from ragcrawl.indexing.pipeline import extracted_page_from_version, index_page_version


def bootstrap() -> None:
    """Enable required Postgres extensions and create the schema. Idempotent."""
    settings = get_settings()
    engine = build_engine(settings)
    bootstrap_schema(engine)
    print("Schema bootstrap complete.")


@dataclass(frozen=True)
class ReindexSummary:
    pages: int
    embedded: int
    reused: int


def reindex(
    job: str | None = None, domain: str | None = None, all_pages: bool = False, force: bool = False
) -> None:
    """Rebuild the HNSW vector index, or re-chunk/re-embed content from
    stored versions (IMPLEMENTATION_PLAN.md Task 5.5/5.7).

    With no scope given, just rebuilds ``ix_chunks_embedding_hnsw`` — cheaper
    than incremental index maintenance after a large bulk load (ARCHITECTURE.md
    §22 risk 3). With ``--job``/``--domain``/``--all``, re-chunks and
    re-embeds from ``page_versions`` alone — zero network access to target
    sites (Task 5.7's DoD) — then rebuilds the index once, after the bulk
    load, per that same §22 risk-3 guidance, rather than paying incremental
    index-maintenance cost on every single re-embedded chunk.
    """
    settings = get_settings()
    engine = build_engine(settings)
    if job is None and domain is None and not all_pages:
        rebuild_vector_index(engine)
        print("Vector index rebuilt.")
        return

    drop_vector_index(engine)
    try:
        summary = reindex_content(engine, job=job, domain=domain, force=force)
        print(
            f"Reindexed {summary.pages} pages: "
            f"{summary.embedded} chunks embedded, {summary.reused} reused."
        )
    finally:
        rebuild_vector_index(engine)
        print("Vector index rebuilt.")


def reindex_content(
    engine: Engine, *, job: str | None = None, domain: str | None = None, force: bool = False
) -> ReindexSummary:
    """Re-chunks and re-embeds every page's *current* version from
    ``page_versions`` alone, with no network fetch. ``force`` bypasses
    chunk-hash reuse — every chunk gets a fresh embedding call."""
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        stmt = select(Page.id).where(Page.current_version_id.is_not(None))
        if job is not None:
            stmt = stmt.where(Page.job_id == uuid.UUID(job))
        if domain is not None:
            stmt = stmt.where(Page.domain_id == domain)
        page_ids = list(session.execute(stmt).scalars())

    pages_done = embedded_total = reused_total = 0
    for page_id in page_ids:
        with session_factory() as session:
            page = session.get(Page, page_id)
            if page is None or page.current_version_id is None:
                continue
            version = session.get(PageVersion, page.current_version_id)
            if version is None:
                continue
            extracted = extracted_page_from_version(page, version)
            result = index_page_version(session, page_id, extracted, force=force)
            session.commit()
        pages_done += 1
        embedded_total += result.embedded_count
        reused_total += result.reused_count

    return ReindexSummary(pages=pages_done, embedded=embedded_total, reused=reused_total)
