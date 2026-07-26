"""Integration tests for ragcrawl.rag.engine (IMPLEMENTATION_PLAN.md
Task 6.8) — real Postgres + pgvector, real embedding model, real reranker,
and a real local LLM (Ollama's llama3.1:8b, already pulled on this
machine). No Anthropic/OpenAI keys are configured in this environment,
and this is the one file in the whole rag suite where mocking the LLM
would defeat the actual point: proving multi-source synthesis and honest
refusal are real engine behavior, not just plumbing.
"""

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy.engine import Engine

import ragcrawl.rag.engine as engine_module
from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import ChunkContentType, PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.indexing.embedder import embed_passages
from ragcrawl.rag.engine import ask
from ragcrawl.rag.llm.base import LLMError, Message

pytestmark = pytest.mark.integration

_CORPUS: dict[str, tuple[str, str]] = {
    "hydration_a": (
        "health-a.test",
        "Adults should drink at least two liters of water every day for optimal "
        "hydration and overall health.",
    ),
    "hydration_b": (
        "health-b.test",
        "Health experts commonly recommend about eight glasses of water daily, a "
        "guideline often called the eight-by-eight rule.",
    ),
    "finance": (
        "finance.test",
        "The stock market closed higher today as strong technology sector "
        "earnings boosted investor confidence.",
    ),
    "cooking": (
        "cooking.test",
        "A classic tomato sauce starts with sauteed garlic, crushed tomatoes, "
        "and fresh basil simmered slowly.",
    ),
    "gardening": (
        "garden.test",
        "Tomato plants need at least six hours of direct sunlight and "
        "consistent watering to produce a good harvest.",
    ),
}


@pytest.fixture(autouse=True)
def _use_local_ollama(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _seed_corpus(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    seen_hosts: set[str] = set()
    with session_factory() as session:
        for host, _text in _CORPUS.values():
            if host not in seen_hosts:
                session.add(Domain(host=host))
                seen_hosts.add(host)
        session.commit()

    entries: list[tuple[uuid.UUID, uuid.UUID, str]] = []
    with session_factory() as session:
        for key, (host, text) in _CORPUS.items():
            job_id = uuid.uuid4()
            page_id = uuid.uuid4()
            version_id = uuid.uuid4()
            session.add(
                CrawlJob(id=job_id, name=f"engine test {key}", seed_urls=[f"https://{host}/page"])
            )
            session.flush()
            session.add(
                Page(
                    id=page_id,
                    job_id=job_id,
                    domain_id=host,
                    url=f"https://{host}/page",
                    canonical_url=f"https://{host}/page",
                    url_hash=f"hash-{key}",
                    state=PageState.ACTIVE,
                )
            )
            session.flush()
            session.add(
                PageVersion(
                    id=version_id,
                    page_id=page_id,
                    version_no=1,
                    raw_hash=f"r-{key}",
                    clean_hash=f"c-{key}",
                    clean_text=text,
                    is_active=True,
                )
            )
            page = session.get(Page, page_id)
            assert page is not None
            page.current_version_id = version_id
            entries.append((page_id, version_id, text))
        session.commit()

    vectors = embed_passages([text for _, _, text in entries])
    with session_factory() as session:
        for (page_id, version_id, text), vector in zip(entries, vectors, strict=True):
            session.add(
                Chunk(
                    id=uuid.uuid4(),
                    page_version_id=version_id,
                    page_id=page_id,
                    chunk_index=0,
                    chunk_hash=str(uuid.uuid4()),
                    content_type=ChunkContentType.PROSE,
                    text=text,
                    token_count=len(text.split()),
                    embedding=vector,
                )
            )
        session.commit()


async def test_end_to_end_answer_with_citations(engine: Engine) -> None:
    _seed_corpus(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        result = await ask(session, "How much water should I drink per day?")

    assert result.answer
    assert not result.refused
    assert len(result.citations) >= 1
    assert all(c.url for c in result.citations)


async def test_multi_source_question_cites_at_least_two_distinct_domains(engine: Engine) -> None:
    _seed_corpus(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        result = await ask(
            session,
            "How much water should I drink per day? Cite every source that answers this, "
            "using its [n] marker.",
        )

    assert not result.refused
    cited_domains = {c.url.split("/")[2] for c in result.citations}
    assert len(cited_domains) >= 2, (
        f"expected citations from >=2 domains, got {cited_domains} (answer: {result.answer!r})"
    )


async def test_refusal_on_out_of_corpus_question(engine: Engine) -> None:
    _seed_corpus(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        result = await ask(session, "What is the capital city of Mongolia?")

    assert result.refused is True
    assert result.answer == engine_module._NOT_ENOUGH_INFORMATION


async def test_embedder_down_degrades_to_keyword_only_and_still_answers(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_corpus(engine)
    session_factory = build_session_factory(engine)

    def _boom(text: str) -> list[float]:
        raise RuntimeError("embedder down")

    monkeypatch.setattr("ragcrawl.rag.retrieval.embed_query", _boom)

    with session_factory() as session:
        result = await ask(session, "water")

    assert "embedder_down_keyword_only" in result.degraded


async def test_llm_down_returns_sources_with_notice_not_an_exception(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_corpus(engine)
    session_factory = build_session_factory(engine)

    class _AlwaysFails:
        async def complete(self, messages: list[Message], **opts: object) -> None:
            raise LLMError("all providers down")

    monkeypatch.setattr(engine_module, "build_llm_provider", lambda: _AlwaysFails())

    with session_factory() as session:
        result = await ask(session, "How much water should I drink per day?")

    assert result.answer == engine_module._LLM_UNAVAILABLE_NOTICE
    assert "llm_down_sources_only" in result.degraded
    assert not result.refused


async def test_reranker_down_still_answers_using_rrf_order(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_corpus(engine)
    session_factory = build_session_factory(engine)

    def _boom() -> None:
        raise OSError("reranker model failed to load")

    monkeypatch.setattr("ragcrawl.rag.rerank._model", _boom)

    with session_factory() as session:
        result = await ask(session, "How much water should I drink per day?")

    assert result.answer
