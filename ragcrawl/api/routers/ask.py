"""``POST /ask`` (streamed SSE or non-streaming) and ``POST /summarize``
(IMPLEMENTATION_PLAN.md Task 7.5, ARCHITECTURE.md §13.3).
"""

import json
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.api.deps import get_sync_session_factory, rate_limit_expensive
from ragcrawl.api.schemas.ask import (
    AskRequest,
    AskResponse,
    CitationOut,
    SummarizeRequest,
    SummarizeResponse,
)
from ragcrawl.api.schemas.envelope import Envelope
from ragcrawl.rag.citations import Citation
from ragcrawl.rag.engine import StreamDone, StreamToken, ask, ask_stream, summarize
from ragcrawl.rag.retrieval import RetrievalFilters

router = APIRouter(tags=["ask"], dependencies=[Depends(rate_limit_expensive)])


def _citation_out(citation: Citation) -> CitationOut:
    return CitationOut(**asdict(citation))


def _sse(event: str, data: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


async def _stream_ask(
    request: Request, session_factory: sessionmaker[Session], body: AskRequest
) -> AsyncIterator[bytes]:
    filters = RetrievalFilters(domain=body.domain, job_id=str(body.job_id) if body.job_id else None)
    with session_factory() as session:
        async for event in ask_stream(session, body.query, mode=body.mode, filters=filters):
            if await request.is_disconnected():
                return  # stop generating into a closed socket
            if isinstance(event, StreamToken):
                yield _sse("token", {"text": event.text})
            elif isinstance(event, StreamDone):
                result = event.result
                yield _sse(
                    "citations",
                    {
                        "citations": [asdict(c) for c in result.citations],
                        "refused": result.refused,
                        "degraded": result.degraded,
                        "trace_id": result.trace_id,
                    },
                )
    yield _sse("done", {})


@router.post(
    "/ask",
    response_model=None,
    summary="Ask a question over the crawled corpus",
    description=(
        "Retrieves, reranks, and answers with inline `[n]` citations. Set "
        "`stream=true` for a `text/event-stream` response emitting `token`, "
        "`citations`, then `done` SSE events; otherwise returns the full "
        "answer in one JSON payload."
    ),
    # response_model=None (required above, since this route's real return type
    # is StreamingResponse | Envelope[AskResponse] — not a valid Pydantic
    # field) also means FastAPI skips AskResponse/CitationOut when building
    # the OpenAPI schema, so openapi-typescript would never generate a type
    # for the frontend's single most important endpoint. `responses=` here is
    # purely documentation (no runtime validation), describing the shape the
    # non-streaming (`stream=false`) path actually returns.
    responses={200: {"model": Envelope[AskResponse]}},
)
async def ask_endpoint(
    body: AskRequest,
    request: Request,
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
) -> StreamingResponse | Envelope[AskResponse]:
    filters = RetrievalFilters(domain=body.domain, job_id=str(body.job_id) if body.job_id else None)

    if body.stream:
        return StreamingResponse(
            _stream_ask(request, session_factory, body), media_type="text/event-stream"
        )

    with session_factory() as session:
        result = await ask(session, body.query, mode=body.mode, filters=filters)
    return Envelope(
        data=AskResponse(
            answer=result.answer,
            citations=[_citation_out(c) for c in result.citations],
            refused=result.refused,
            degraded=result.degraded,
            trace_id=result.trace_id,
        )
    )


@router.post(
    "/summarize",
    response_model=Envelope[SummarizeResponse],
    summary="Summarize a page or a domain",
    description="Exactly one of `page_id`/`domain` must be given.",
)
async def summarize_endpoint(
    body: SummarizeRequest,
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
) -> Envelope[SummarizeResponse]:
    with session_factory() as session:
        try:
            summary = await summarize(session, page_id=body.page_id, domain=body.domain)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Envelope(data=SummarizeResponse(summary=summary))
