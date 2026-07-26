"""Per-domain and per-page diversity cap (IMPLEMENTATION_PLAN.md Task 6.2,
ARCHITECTURE.md §13.2).

Without this, one comprehensive page monopolizes every top-k slot and the
answer is single-sourced — this ~10-line cap is what makes multi-source
synthesis (F20) a structural property of the pipeline rather than a hope.
"""

from ragcrawl.core.config import get_settings
from ragcrawl.rag.retrieval import RetrievedChunk

_TOP_N = 12


def apply_diversity_cap(
    chunks: list[RetrievedChunk],
    *,
    max_per_domain: int | None = None,
    max_per_page: int | None = None,
    top_n: int = _TOP_N,
) -> list[RetrievedChunk]:
    """``chunks`` must already be in descending relevance order (RRF score).
    Keeps that relative order — this only *removes* entries that would
    exceed a cap, never reorders the survivors."""
    settings = get_settings()
    domain_cap = max_per_domain if max_per_domain is not None else settings.diversity_max_per_domain
    page_cap = max_per_page if max_per_page is not None else settings.diversity_max_per_page

    domain_counts: dict[str, int] = {}
    page_counts: dict[str, int] = {}
    kept: list[RetrievedChunk] = []

    for chunk in chunks:
        if domain_counts.get(chunk.domain, 0) >= domain_cap:
            continue
        if page_counts.get(chunk.page_id, 0) >= page_cap:
            continue
        kept.append(chunk)
        domain_counts[chunk.domain] = domain_counts.get(chunk.domain, 0) + 1
        page_counts[chunk.page_id] = page_counts.get(chunk.page_id, 0) + 1
        if len(kept) >= top_n:
            break

    return kept
