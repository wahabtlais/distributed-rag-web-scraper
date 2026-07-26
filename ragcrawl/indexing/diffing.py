"""Chunk-hash diff engine for incremental re-embedding
(IMPLEMENTATION_PLAN.md Task 5.3, ARCHITECTURE.md §12.4).

The most production-inspired mechanism in the system: comparing new chunk
hashes against the previous version's tells us, per chunk, whether to
reuse an existing vector (free — no embed call), embed it (new/changed
content), or retire it (no longer present) — purely by hash membership,
never by position, so a reordered-but-unchanged chunk is still reused.
"""

from dataclasses import dataclass

from ragcrawl.indexing.embedder import embed_passages


@dataclass(frozen=True)
class DiffedChunk:
    chunk_hash: str
    text: str
    vector: list[float] | None  # None for a reused chunk — caller copies the previous vector row
    reused: bool


@dataclass(frozen=True)
class ChunkDiffResult:
    chunks: list[DiffedChunk]  # one entry per chunk in the new version, in order
    retired_hashes: list[str]  # present in the previous version, absent from this one
    reused_count: int
    embedded_count: int
    retired_count: int


def diff_and_embed(
    previous_hashes: list[str], new_chunks: list[tuple[str, str]]
) -> ChunkDiffResult:
    """``new_chunks`` is ``[(chunk_hash, text), ...]`` for the version
    being written. Chunks whose hash already existed in
    ``previous_hashes`` are reused (no embed call — the caller copies the
    vector from the previous version's row); everything else is embedded
    in exactly one batched call, however many chunks that turns out to be.
    """
    previous_set = set(previous_hashes)
    new_hash_set = {chunk_hash for chunk_hash, _ in new_chunks}

    to_embed = [(h, text) for h, text in new_chunks if h not in previous_set]
    embedded_vectors = embed_passages([text for _, text in to_embed]) if to_embed else []
    vector_by_hash = dict(zip((h for h, _ in to_embed), embedded_vectors, strict=True))

    chunks = [
        DiffedChunk(
            chunk_hash=chunk_hash,
            text=text,
            vector=vector_by_hash.get(chunk_hash),
            reused=chunk_hash in previous_set,
        )
        for chunk_hash, text in new_chunks
    ]
    retired = [h for h in previous_hashes if h not in new_hash_set]

    return ChunkDiffResult(
        chunks=chunks,
        retired_hashes=retired,
        reused_count=sum(1 for c in chunks if c.reused),
        embedded_count=len(to_embed),
        retired_count=len(retired),
    )
