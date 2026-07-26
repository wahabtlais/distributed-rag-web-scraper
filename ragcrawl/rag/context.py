"""Context assembly (IMPLEMENTATION_PLAN.md Task 6.4, ARCHITECTURE.md §13.2).

Overlap trimming undoes the chunker's own inter-chunk overlap (Task 5.1):
truly adjacent chunks (consecutive ``chunk_index`` within the same page)
share a prefix/suffix span by design, which would otherwise be duplicated
in the assembled context. Token-budget enforcement keeps the
highest-scored chunks first and stops at the first one that would exceed
the budget, rather than skipping around to pack more in — "drop the
lowest-scored chunks first" means a contiguous cutoff, not bin-packing.
"""

from dataclasses import dataclass, replace

from ragcrawl.core.config import get_settings
from ragcrawl.indexing.chunker import token_count
from ragcrawl.rag.retrieval import RetrievedChunk


@dataclass(frozen=True)
class ContextBlock:
    number: int
    text: str
    url: str
    title: str | None
    crawled_at: str
    chunk_id: str
    version_no: int
    score: float


def _trim_overlap(previous_text: str, text: str) -> str:
    """If ``text`` starts with a suffix of ``previous_text``, strip that
    shared span — the longest one found wins, so a short accidental match
    doesn't cut off real content."""
    max_check = min(len(previous_text), len(text))
    for overlap_len in range(max_check, 0, -1):
        if previous_text[-overlap_len:] == text[:overlap_len]:
            return text[overlap_len:].lstrip()
    return text


def _dedupe_overlap(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    by_page: dict[str, list[RetrievedChunk]] = {}
    for chunk in chunks:
        by_page.setdefault(chunk.page_id, []).append(chunk)

    trimmed_text_by_id: dict[str, str] = {}
    for page_chunks in by_page.values():
        ordered = sorted(page_chunks, key=lambda c: c.chunk_index)
        for previous, current in zip(ordered, ordered[1:], strict=False):
            if current.chunk_index != previous.chunk_index + 1:
                continue  # not actually adjacent in the source document
            previous_text = trimmed_text_by_id.get(previous.chunk_id, previous.text)
            trimmed_text_by_id[current.chunk_id] = _trim_overlap(previous_text, current.text)

    return [
        replace(chunk, text=trimmed_text_by_id[chunk.chunk_id])
        if chunk.chunk_id in trimmed_text_by_id
        else chunk
        for chunk in chunks
    ]


def assemble_context(
    chunks: list[RetrievedChunk], *, token_budget: int | None = None
) -> list[ContextBlock]:
    settings = get_settings()
    budget = token_budget if token_budget is not None else settings.context_token_budget

    ranked = sorted(_dedupe_overlap(chunks), key=lambda c: c.score, reverse=True)

    kept: list[RetrievedChunk] = []
    total_tokens = 0
    for chunk in ranked:
        tokens = token_count(chunk.text)
        if total_tokens + tokens > budget:
            break
        kept.append(chunk)
        total_tokens += tokens

    return [
        ContextBlock(
            number=index + 1,
            text=chunk.text,
            url=chunk.url,
            title=chunk.title,
            crawled_at=chunk.crawled_at.date().isoformat(),
            chunk_id=chunk.chunk_id,
            version_no=chunk.version_no,
            score=chunk.score,
        )
        for index, chunk in enumerate(kept)
    ]
