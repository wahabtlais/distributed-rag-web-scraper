"""RAG engine: embed -> retrieve -> diversity -> rerank -> assemble ->
generate -> cite, with tracing and honest refusal (IMPLEMENTATION_PLAN.md
Task 6.8/7.5, ARCHITECTURE.md §13).

Degradation ladder (ARCHITECTURE.md §10, never a 500 for a degraded
dependency): embedder down -> keyword-only retrieval; reranker down -> RRF
order used directly (handled transparently inside ``rerank()``); LLM down
(after the full provider fallback chain) -> the retrieved sources are
still returned, with a notice instead of a generated answer.
"""

import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ragcrawl.core.config import get_settings
from ragcrawl.core.models import Page, PageVersion, QaTrace
from ragcrawl.rag.citations import Citation, resolve_citations
from ragcrawl.rag.context import ContextBlock, assemble_context
from ragcrawl.rag.diversity import apply_diversity_cap
from ragcrawl.rag.llm.base import LLMError, Message
from ragcrawl.rag.llm.factory import build_llm_provider
from ragcrawl.rag.prompts import build_messages, completion_temperature
from ragcrawl.rag.rerank import rerank
from ragcrawl.rag.retrieval import RetrievalFilters, RetrievalMode, RetrievedChunk, hybrid_search

_NOT_ENOUGH_INFORMATION = (
    "I don't have enough information in the indexed content to answer this confidently."
)
_LLM_UNAVAILABLE_NOTICE = (
    "The language model is currently unavailable. Here are the most relevant sources found:"
)
_SUMMARIZE_SYSTEM_PROMPT = (
    "Summarize the following content concisely and accurately in 3-5 sentences. "
    "Do not add information that isn't present in the text."
)
_SUMMARIZE_DOMAIN_PAGE_LIMIT = 5
_SUMMARIZE_CHAR_BUDGET = 8000


@dataclass(frozen=True)
class AskResult:
    answer: str
    citations: list[Citation]
    also_retrieved: list[ContextBlock]
    refused: bool
    degraded: list[str]
    trace_id: str


@dataclass(frozen=True)
class StreamToken:
    text: str


@dataclass(frozen=True)
class StreamDone:
    result: AskResult


StreamEvent = StreamToken | StreamDone


@dataclass(frozen=True)
class _Prepared:
    retrieved: list[RetrievedChunk]
    reranked: list[RetrievedChunk]
    contexts: list[ContextBlock]
    degraded: list[str]
    refuse: bool


def _prepare(
    session: Session, query: str, mode: RetrievalMode, filters: RetrievalFilters | None
) -> _Prepared:
    degraded: list[str] = []
    retrieved = _retrieve_with_degradation(session, query, mode, filters, degraded)
    diversified = apply_diversity_cap(retrieved)
    reranked = rerank(query, diversified)
    contexts = assemble_context(reranked)
    return _Prepared(retrieved, reranked, contexts, degraded, _should_refuse(reranked))


async def ask(
    session: Session,
    query: str,
    *,
    mode: RetrievalMode = "hybrid",
    filters: RetrievalFilters | None = None,
) -> AskResult:
    start = time.monotonic()
    prepared = _prepare(session, query, mode, filters)

    if prepared.refuse:
        return _finish(
            session,
            query=query,
            retrieved=prepared.retrieved,
            reranked=prepared.reranked,
            answer=_NOT_ENOUGH_INFORMATION,
            citations=[],
            contexts=prepared.contexts,
            also_retrieved=prepared.contexts,
            model=None,
            token_counts=None,
            refused=True,
            degraded=prepared.degraded,
            start=start,
        )

    messages = build_messages(query, prepared.contexts)
    provider = build_llm_provider()
    try:
        completion = await provider.complete(messages, temperature=completion_temperature())
    except LLMError:
        return _finish(
            session,
            query=query,
            retrieved=prepared.retrieved,
            reranked=prepared.reranked,
            answer=_LLM_UNAVAILABLE_NOTICE,
            citations=[],
            contexts=prepared.contexts,
            also_retrieved=prepared.contexts,
            model=None,
            token_counts=None,
            refused=False,
            degraded=[*prepared.degraded, "llm_down_sources_only"],
            start=start,
        )

    citations, also_retrieved = resolve_citations(completion.text, prepared.contexts)
    return _finish(
        session,
        query=query,
        retrieved=prepared.retrieved,
        reranked=prepared.reranked,
        answer=completion.text,
        citations=citations,
        contexts=prepared.contexts,
        also_retrieved=also_retrieved,
        model=completion.model,
        token_counts={"input": completion.input_tokens, "output": completion.output_tokens},
        refused=False,
        degraded=prepared.degraded,
        start=start,
    )


async def ask_stream(
    session: Session,
    query: str,
    *,
    mode: RetrievalMode = "hybrid",
    filters: RetrievalFilters | None = None,
) -> AsyncIterator[StreamEvent]:
    """Yields ``StreamToken``s as they arrive, then exactly one ``StreamDone``
    carrying the full ``AskResult`` (citations already resolved, trace
    already written) — the API layer maps these to SSE ``token``/
    ``citations``+``done`` events. If the caller stops iterating (a client
    disconnect), Python's async generator protocol closes this generator at
    its current suspension point, which propagates into the underlying
    provider's own streaming call.
    """
    start = time.monotonic()
    prepared = _prepare(session, query, mode, filters)

    if prepared.refuse:
        yield StreamToken(_NOT_ENOUGH_INFORMATION)
        result = _finish(
            session,
            query=query,
            retrieved=prepared.retrieved,
            reranked=prepared.reranked,
            answer=_NOT_ENOUGH_INFORMATION,
            citations=[],
            contexts=prepared.contexts,
            also_retrieved=prepared.contexts,
            model=None,
            token_counts=None,
            refused=True,
            degraded=prepared.degraded,
            start=start,
        )
        yield StreamDone(result)
        return

    messages = build_messages(query, prepared.contexts)
    provider = build_llm_provider()
    collected: list[str] = []
    try:
        async for token in provider.stream(messages, temperature=completion_temperature()):
            collected.append(token)
            yield StreamToken(token)
    except LLMError:
        yield StreamToken(_LLM_UNAVAILABLE_NOTICE)
        result = _finish(
            session,
            query=query,
            retrieved=prepared.retrieved,
            reranked=prepared.reranked,
            answer=_LLM_UNAVAILABLE_NOTICE,
            citations=[],
            contexts=prepared.contexts,
            also_retrieved=prepared.contexts,
            model=None,
            token_counts=None,
            refused=False,
            degraded=[*prepared.degraded, "llm_down_sources_only"],
            start=start,
        )
        yield StreamDone(result)
        return

    full_text = "".join(collected)
    citations, also_retrieved = resolve_citations(full_text, prepared.contexts)
    result = _finish(
        session,
        query=query,
        retrieved=prepared.retrieved,
        reranked=prepared.reranked,
        answer=full_text,
        citations=citations,
        contexts=prepared.contexts,
        also_retrieved=also_retrieved,
        model=None,
        token_counts=None,
        refused=False,
        degraded=prepared.degraded,
        start=start,
    )
    yield StreamDone(result)


def _retrieve_with_degradation(
    session: Session,
    query: str,
    mode: RetrievalMode,
    filters: RetrievalFilters | None,
    degraded: list[str],
) -> list[RetrievedChunk]:
    if mode == "keyword":
        return hybrid_search(session, query, mode=mode, filters=filters, k=30)
    try:
        return hybrid_search(session, query, mode=mode, filters=filters, k=30)
    except Exception:
        degraded.append("embedder_down_keyword_only")
        return hybrid_search(session, query, mode="keyword", filters=filters, k=30)


def _should_refuse(reranked: list[RetrievedChunk]) -> bool:
    settings = get_settings()
    if not reranked:
        return True
    if not settings.reranker_enabled:
        return False
    return reranked[0].score < settings.rag_refusal_score_threshold


def _finish(
    session: Session,
    *,
    query: str,
    retrieved: list[RetrievedChunk],
    reranked: list[RetrievedChunk],
    answer: str,
    citations: list[Citation],
    contexts: list[ContextBlock],
    also_retrieved: list[ContextBlock],
    model: str | None,
    token_counts: dict[str, int | None] | None,
    refused: bool,
    degraded: list[str],
    start: float,
) -> AskResult:
    chunk_id_by_number = {block.number: block.chunk_id for block in contexts}
    used_chunk_ids = [
        uuid.UUID(chunk_id_by_number[c.n]) for c in citations if c.n in chunk_id_by_number
    ]

    latency_ms = int((time.monotonic() - start) * 1000)
    trace = QaTrace(
        id=uuid.uuid4(),
        query=query,
        retrieved_chunk_ids=[uuid.UUID(chunk.chunk_id) for chunk in retrieved],
        rerank_scores=[chunk.score for chunk in reranked],
        used_chunk_ids=used_chunk_ids,
        answer=answer,
        citations=[asdict(c) for c in citations],
        model=model,
        latency_ms=latency_ms,
        token_counts=token_counts,
    )
    session.add(trace)
    session.commit()

    return AskResult(
        answer=answer,
        citations=citations,
        also_retrieved=also_retrieved,
        refused=refused,
        degraded=degraded,
        trace_id=str(trace.id),
    )


async def summarize(
    session: Session, *, page_id: uuid.UUID | None = None, domain: str | None = None
) -> str:
    """Summarizes a single page's current version, or (for a domain) up to
    ``_SUMMARIZE_DOMAIN_PAGE_LIMIT`` pages' current versions within a
    character budget. No citations — a summary isn't a grounded answer to
    a specific question, just a digest of what's there."""
    texts = _gather_summarize_content(session, page_id=page_id, domain=domain)
    if not texts:
        raise ValueError("no content found to summarize")

    messages: list[Message] = [
        {"role": "system", "content": _SUMMARIZE_SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n---\n\n".join(texts)},
    ]
    provider = build_llm_provider()
    completion = await provider.complete(messages, temperature=completion_temperature())
    return completion.text


def _gather_summarize_content(
    session: Session, *, page_id: uuid.UUID | None, domain: str | None
) -> list[str]:
    if page_id is not None:
        page = session.get(Page, page_id)
        if page is None or page.current_version_id is None:
            return []
        version = session.get(PageVersion, page.current_version_id)
        return [version.clean_text] if version is not None and version.clean_text else []

    stmt = (
        select(Page)
        .where(Page.domain_id == domain, Page.current_version_id.is_not(None))
        .limit(_SUMMARIZE_DOMAIN_PAGE_LIMIT)
    )
    pages = session.execute(stmt).scalars().all()

    texts: list[str] = []
    remaining = _SUMMARIZE_CHAR_BUDGET
    for page in pages:
        version = session.get(PageVersion, page.current_version_id)
        if version is None or not version.clean_text or remaining <= 0:
            continue
        excerpt = version.clean_text[:remaining]
        texts.append(excerpt)
        remaining -= len(excerpt)
    return texts
