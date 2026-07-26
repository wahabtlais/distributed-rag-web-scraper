"""Integration tests for /api/v1/ask and /api/v1/summarize
(IMPLEMENTATION_PLAN.md Task 7.5) — real Postgres + pgvector, real
embedding model, and the real local Ollama model (no Anthropic/OpenAI key
configured in this environment; see tests/integration/rag/test_engine.py
for the full engine-level test suite this reuses the LLM setup from).
This file is about the API's own wiring: SSE event framing, the
non-streaming payload shape, and the summarize endpoint — not re-proving
retrieval/rerank/citation correctness already covered elsewhere.
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import ChunkContentType, PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.indexing.embedder import embed_passages

pytestmark = pytest.mark.integration

_API_KEY = "test-key"
_HEADERS = {"X-API-Key": _API_KEY}
_CONTENT = "Adults should drink at least two liters of water every day for optimal hydration."


@pytest.fixture(autouse=True)
def _use_local_ollama(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", _API_KEY)
    # /ask and /summarize share the "expensive" rate-limit tier (default 1
    # req/s) — several tests in this file call one within the same second,
    # which is a test-isolation concern, not something to lower to.
    monkeypatch.setenv("API_RATE_LIMIT_RPS_EXPENSIVE", "100")
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def _seed_page(engine: Engine, text: str = _CONTENT) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    version_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="ask test", seed_urls=["https://x/page"]))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=f"https://{host}/page",
                canonical_url=f"https://{host}/page",
                url_hash="deadbeef",
                state=PageState.ACTIVE,
            )
        )
        session.commit()
    with session_factory() as session:
        session.add(
            PageVersion(
                id=version_id,
                page_id=page_id,
                version_no=1,
                raw_hash="r",
                clean_hash="c",
                clean_text=text,
                is_active=True,
            )
        )
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version_id
        session.commit()
    with session_factory() as session:
        vector = embed_passages([text])[0]
        session.add(
            Chunk(
                id=uuid.uuid4(),
                page_version_id=version_id,
                page_id=page_id,
                chunk_index=0,
                chunk_hash=uuid.uuid4().hex,
                content_type=ChunkContentType.PROSE,
                text=text,
                token_count=len(text.split()),
                embedding=vector,
            )
        )
        session.commit()
    return page_id


def _parse_sse(raw: str) -> list[tuple[str, str]]:
    events = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = block.splitlines()
        event = next(line.removeprefix("event: ") for line in lines if line.startswith("event:"))
        data = next(line.removeprefix("data: ") for line in lines if line.startswith("data:"))
        events.append((event, data))
    return events


def test_non_streaming_ask_returns_full_payload(client: TestClient, engine: Engine) -> None:
    _seed_page(engine)

    response = client.post(
        "/api/v1/ask",
        json={"query": "How much water should I drink per day?", "stream": False},
        headers=_HEADERS,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["answer"]
    assert "trace_id" in data
    assert isinstance(data["citations"], list)
    assert isinstance(data["degraded"], list)


def test_streaming_ask_yields_tokens_then_citations_then_done(
    client: TestClient, engine: Engine
) -> None:
    _seed_page(engine)

    with client.stream(
        "POST",
        "/api/v1/ask",
        json={"query": "How much water should I drink per day?", "stream": True},
        headers=_HEADERS,
    ) as response:
        raw = "".join(response.iter_text())

    events = _parse_sse(raw)
    event_types = [name for name, _data in events]

    assert "token" in event_types
    assert event_types.count("citations") == 1
    assert event_types[-1] == "done"
    assert event_types.index("citations") > event_types.index("token")


def test_ask_requires_api_key(client: TestClient) -> None:
    response = client.post("/api/v1/ask", json={"query": "anything", "stream": False})

    assert response.status_code == 401


def test_summarize_a_page(client: TestClient, engine: Engine) -> None:
    page_id = _seed_page(engine)

    response = client.post("/api/v1/summarize", json={"page_id": str(page_id)}, headers=_HEADERS)

    assert response.status_code == 200
    assert response.json()["data"]["summary"]


def test_summarize_requires_exactly_one_target(client: TestClient) -> None:
    response = client.post("/api/v1/summarize", json={}, headers=_HEADERS)

    assert response.status_code == 422


def test_summarize_unknown_page_is_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/summarize", json={"page_id": str(uuid.uuid4())}, headers=_HEADERS
    )

    assert response.status_code == 404
