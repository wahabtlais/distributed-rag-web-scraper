"""``GET /search`` — exposes all three retrieval modes (IMPLEMENTATION_PLAN.md
Task 7.4, ARCHITECTURE.md §13.2).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.api.deps import get_sync_session_factory, require_api_key_for_reads
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.api.schemas.search import SearchResponse, SearchResultItem
from ragcrawl.rag.retrieval import RetrievalFilters, RetrievalMode, RetrievedChunk, hybrid_search

router = APIRouter(
    prefix="/search", tags=["search"], dependencies=[Depends(require_api_key_for_reads)]
)

_SNIPPET_CHARS = 240


def _snippet(text: str) -> str:
    stripped = text.strip()
    if len(stripped) <= _SNIPPET_CHARS:
        return stripped
    return stripped[:_SNIPPET_CHARS].rstrip() + "…"


def _search_sync(
    session_factory: sessionmaker[Session],
    q: str,
    mode: RetrievalMode,
    k: int,
    domain: str | None,
) -> list[RetrievedChunk]:
    with session_factory() as session:
        return hybrid_search(session, q, mode=mode, filters=RetrievalFilters(domain=domain), k=k)


@router.get(
    "",
    response_model=Envelope[SearchResponse],
    summary="Hybrid vector + keyword search",
    description=(
        "Runs vector KNN and keyword full-text search, fused by Reciprocal "
        "Rank Fusion. `mode` selects `hybrid` (default), `vector`, or `keyword`."
    ),
)
async def search(
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
    q: Annotated[str, Query(min_length=1)],
    mode: RetrievalMode = "hybrid",
    k: Annotated[int, Query(ge=1, le=50)] = 12,
    domain: str | None = None,
) -> Envelope[SearchResponse]:
    # ragcrawl.rag.retrieval.hybrid_search is entirely sync (no async parts
    # to justify calling it inline) — offload to a thread so it doesn't
    # block the event loop for other concurrent requests.
    chunks = await run_in_threadpool(_search_sync, session_factory, q, mode, k, domain)

    return Envelope(
        data=SearchResponse(
            query=q,
            mode=mode,
            results=[
                SearchResultItem(
                    chunk_id=chunk.chunk_id,
                    score=chunk.score,
                    url=chunk.url,
                    title=chunk.title,
                    heading_path=chunk.heading_path,
                    snippet=_snippet(chunk.text),
                )
                for chunk in chunks
            ],
        )
    )
