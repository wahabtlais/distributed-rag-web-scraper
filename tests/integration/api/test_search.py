"""Integration tests for /api/v1/search (IMPLEMENTATION_PLAN.md Task 7.4).
Real Postgres + pgvector + a real embedding model — this file proves the
API layer correctly wires mode-switching and filters through to real
retrieval; tests/integration/rag/test_retrieval.py already covers the
retrieval algorithm's own correctness in depth.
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

_CHUNKS = {
    "identifier": (
        "Product code ZQXW9931 requires firmware version 2.4 or later before installation."
    ),
    "decoy": "Product code MNBV1122 requires firmware version 2.4 or later before installation.",
    "distractor_1": "Our office is located in a converted warehouse near the river.",
    "distractor_2": "The quarterly report shows revenue growth across all regions.",
    "distractor_3": "Please recycle all packaging materials after unboxing the device.",
    "distractor_4": "The hiking trail winds through a dense forest before reaching the summit.",
    "distractor_5": "Fresh basil and tomatoes make a simple, delicious summer salad.",
    "distractor_6": "The orchestra will perform three symphonies during the evening concert.",
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", _API_KEY)
    get_settings.cache_clear()
    from ragcrawl.api.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def _seed_corpus(engine: Engine, *, domain: str | None = None) -> tuple[dict[str, uuid.UUID], str]:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = domain or f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    version_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="search test", seed_urls=["https://x/page"]))
        if domain is None:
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
                url_hash=uuid.uuid4().hex,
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
                clean_text="combined",
                is_active=True,
            )
        )
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version_id
        session.commit()

    keys = list(_CHUNKS.keys())
    texts = [_CHUNKS[key] for key in keys]
    vectors = embed_passages(texts)
    chunk_ids: dict[str, uuid.UUID] = {}
    with session_factory() as session:
        for index, (key, text, vector) in enumerate(zip(keys, texts, vectors, strict=True)):
            chunk_id = uuid.uuid4()
            chunk_ids[key] = chunk_id
            session.add(
                Chunk(
                    id=chunk_id,
                    page_version_id=version_id,
                    page_id=page_id,
                    chunk_index=index,
                    chunk_hash=f"hash-{key}-{uuid.uuid4().hex[:6]}",
                    content_type=ChunkContentType.PROSE,
                    text=text,
                    token_count=len(text.split()),
                    embedding=vector,
                )
            )
        session.commit()
    return chunk_ids, host


def test_empty_query_is_422(client: TestClient) -> None:
    response = client.get("/api/v1/search", params={"q": ""}, headers=_HEADERS)

    assert response.status_code == 422


def test_missing_query_is_422(client: TestClient) -> None:
    response = client.get("/api/v1/search", headers=_HEADERS)

    assert response.status_code == 422


def test_k_is_respected(client: TestClient, engine: Engine) -> None:
    _seed_corpus(engine)

    response = client.get(
        "/api/v1/search", params={"q": "product", "k": 2, "mode": "keyword"}, headers=_HEADERS
    )

    results = response.json()["data"]["results"]
    assert len(results) <= 2


def test_mode_switching_produces_different_results(client: TestClient, engine: Engine) -> None:
    chunk_ids, _host = _seed_corpus(engine)

    keyword_response = client.get(
        "/api/v1/search", params={"q": "ZQXW9931", "mode": "keyword", "k": 3}, headers=_HEADERS
    )
    semantic_response = client.get(
        "/api/v1/search", params={"q": "ZQXW9931", "mode": "semantic", "k": 3}, headers=_HEADERS
    )

    keyword_ids = {r["chunk_id"] for r in keyword_response.json()["data"]["results"]}
    semantic_ids = {r["chunk_id"] for r in semantic_response.json()["data"]["results"]}

    identifier_id = str(chunk_ids["identifier"])
    decoy_id = str(chunk_ids["decoy"])
    assert identifier_id in keyword_ids
    assert decoy_id not in keyword_ids  # keyword uniquely disambiguates
    assert keyword_ids != semantic_ids  # measurably different orderings/membership


def test_domain_filter_is_applied(client: TestClient, engine: Engine) -> None:
    chunk_ids_a, host_a = _seed_corpus(engine)
    _seed_corpus(engine)  # a second, distinct domain — must not leak into a filtered search

    filtered = client.get(
        "/api/v1/search",
        params={"q": "ZQXW9931", "mode": "keyword", "domain": host_a},
        headers=_HEADERS,
    )
    filtered_ids = {r["chunk_id"] for r in filtered.json()["data"]["results"]}
    assert filtered_ids == {str(chunk_ids_a["identifier"])}

    empty = client.get(
        "/api/v1/search",
        params={"q": "ZQXW9931", "mode": "keyword", "domain": "does-not-exist.test"},
        headers=_HEADERS,
    )
    assert empty.json()["data"]["results"] == []


def test_requires_api_key(client: TestClient) -> None:
    response = client.get("/api/v1/search", params={"q": "anything"})

    assert response.status_code == 401
