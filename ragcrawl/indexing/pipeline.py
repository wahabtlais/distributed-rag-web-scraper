"""Chunk -> diff -> embed -> upsert -> activate pipeline
(IMPLEMENTATION_PLAN.md Task 5.6, ARCHITECTURE.md §13.1).

Chunking, hashing, diffing, and embedding are all CPU/network work with no
transactional requirement of their own — they run first, outside any
write transaction. Only the final activation swap (new chunks in, old
chunks retired) needs to be one transaction, so retrieval never sees a
version with zero active chunks or two versions' chunks active at once.
A failure anywhere before that transaction commits leaves the previous
version's chunks exactly as they were.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ragcrawl.core.hashing import chunk_hash
from ragcrawl.core.models import Chunk as ChunkRow
from ragcrawl.core.models import Page, PageVersion
from ragcrawl.extract.schema import ExtractedPage
from ragcrawl.indexing.chunker import Chunk as ChunkSpan
from ragcrawl.indexing.chunker import chunk_code_block, chunk_list, chunk_prose, chunk_table
from ragcrawl.indexing.diffing import diff_and_embed
from ragcrawl.indexing.store import ChunkUpsert, PgVectorStore


@dataclass(frozen=True)
class IndexResult:
    embedded_count: int
    reused_count: int
    retired_count: int


def index_page_version(
    session: Session, page_id: uuid.UUID, extracted_page: ExtractedPage, *, force: bool = False
) -> IndexResult:
    """Indexes the page's *current* version (``pages.current_version_id``,
    already set by ``write_version`` before this ever runs) against
    whatever chunks are presently active for the page.

    ``force`` (IMPLEMENTATION_PLAN.md Task 5.7's ``reindex --force``)
    bypasses chunk-hash reuse entirely — every chunk is re-embedded even
    if an identical one is already active, for operators who changed the
    embedding model or chunk-size tuning and need every vector rebuilt.
    """
    page = session.execute(select(Page).where(Page.id == page_id).with_for_update()).scalar_one()
    if page.current_version_id is None:
        raise RuntimeError(
            f"page {page_id} has no current_version_id — write_version must run first"
        )
    new_version_id = page.current_version_id

    spans = _chunk_extracted_page(extracted_page)
    previous = _active_chunks_by_hash(session, page_id)
    previous_embeddings = _resolved_embeddings(previous)
    # Normally new_version_id has no rows yet (a fresh PageVersion from a
    # real crawl). A reindex (Task 5.7) re-processes the *same* version —
    # no new crawl, so this is non-empty, and its ids must be reused rather
    # than minted fresh, or the (page_version_id, chunk_index) unique
    # constraint collides with the prior indexing pass's own rows.
    existing_ids_by_index = _existing_chunk_ids_by_index(session, new_version_id)
    diff = diff_and_embed(
        previous_hashes=[] if force else list(previous.keys()),
        new_chunks=[(chunk_hash(span.text), span.text) for span in spans],
    )

    upserts = [
        ChunkUpsert(
            id=existing_ids_by_index.get(index, uuid.uuid4()),
            page_version_id=new_version_id,
            page_id=page_id,
            chunk_index=index,
            chunk_hash=diffed.chunk_hash,
            content_type=span.content_type,
            text=diffed.text,
            token_count=span.token_count,
            heading_path=span.heading_path,
            char_start=span.char_start,
            char_end=span.char_end,
            embedding=diffed.vector
            if diffed.vector is not None
            else previous_embeddings[diffed.chunk_hash],
        )
        for index, (span, diffed) in enumerate(zip(spans, diff.chunks, strict=True))
    ]

    # Everything from the previous state that isn't one of the rows just
    # kept in place (an unchanged position within the same version, on a
    # reindex) gets retired — the old version's chunks on a real recrawl,
    # or stale trailing positions if a reindex produced fewer chunks.
    kept_ids = {upsert.id for upsert in upserts}
    to_retire = [row.id for row in previous.values() if row.id not in kept_ids]

    store = PgVectorStore(session)
    store.upsert(upserts)
    store.retire(to_retire)

    return IndexResult(
        embedded_count=diff.embedded_count,
        reused_count=diff.reused_count,
        retired_count=len(to_retire),
    )


def _chunk_extracted_page(page: ExtractedPage) -> list[ChunkSpan]:
    spans: list[ChunkSpan] = list(chunk_prose(page.clean_text))
    for table in page.tables:
        spans.extend(chunk_table(table.markdown_parts))
    for list_entry in page.lists:
        spans.append(chunk_list(list_entry.items))
    for block in page.code_blocks:
        spans.append(chunk_code_block(block.text))
    return spans


def _active_chunks_by_hash(session: Session, page_id: uuid.UUID) -> dict[str, ChunkRow]:
    stmt = select(ChunkRow).where(ChunkRow.page_id == page_id, ChunkRow.is_active.is_(True))
    rows = session.execute(stmt).scalars().all()
    return {row.chunk_hash: row for row in rows}


def _existing_chunk_ids_by_index(session: Session, version_id: uuid.UUID) -> dict[int, uuid.UUID]:
    stmt = select(ChunkRow.chunk_index, ChunkRow.id).where(ChunkRow.page_version_id == version_id)
    return {index: chunk_id for index, chunk_id in session.execute(stmt)}


def _resolved_embeddings(previous: dict[str, ChunkRow]) -> dict[str, list[float]]:
    """Every stored chunk was itself upserted with a real embedding — this
    just narrows the ORM column's nullable type, backed by a real check
    rather than an unchecked cast."""
    resolved: dict[str, list[float]] = {}
    for chunk_hash_value, row in previous.items():
        if row.embedding is None:
            raise RuntimeError(f"active chunk {row.id} has no embedding")
        resolved[chunk_hash_value] = row.embedding
    return resolved


def extracted_page_from_version(page: Page, version: PageVersion) -> ExtractedPage:
    """Reconstructs a full ``ExtractedPage`` from durable storage alone —
    no recrawl (IMPLEMENTATION_PLAN.md Task 5.7's whole point). Requires
    ``structured_data`` to hold everything ARCHITECTURE.md §8 names for it
    (headings/tables/lists/code_blocks/metadata/links/publish_date) —
    see docs/DECISIONS.md 2026-07-26 for the bug this depended on fixing.
    """
    if version.clean_text is None or version.word_count is None or version.language is None:
        raise RuntimeError(f"page_version {version.id} is missing fields required to reindex")
    payload: dict[str, Any] = {
        "url": page.url,
        "title": version.title,
        "clean_text": version.clean_text,
        "word_count": version.word_count,
        "language": version.language,
        **(version.structured_data or {}),
    }
    return ExtractedPage.model_validate(payload)
