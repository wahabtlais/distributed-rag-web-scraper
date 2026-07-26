"""Integration tests for ragcrawl.indexing.store (IMPLEMENTATION_PLAN.md
Task 5.4) — real Postgres + pgvector. Uses simple synthetic 384-dim
vectors rather than the real embedding model — this file is about the
store's own mechanics (upsert/search/retire/filters), not embedding
quality.
"""

import time
import uuid

import pytest
from sqlalchemy.engine import Engine

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import ChunkContentType, PageState
from ragcrawl.core.models import CrawlJob, Domain, Page, PageVersion
from ragcrawl.indexing.store import ChunkUpsert, PgVectorStore, SearchFilters

pytestmark = pytest.mark.integration


def _vector(seed: float) -> list[float]:
    vector = [0.0] * 384
    vector[0] = seed
    vector[1] = 1.0
    return vector


def _seed_page_version(engine: Engine) -> tuple[uuid.UUID, uuid.UUID]:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    version_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="store test", seed_urls=["https://x/page"]))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url="https://x/page",
                canonical_url="https://x/page",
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
                clean_text="text",
                is_active=True,
            )
        )
        session.commit()
    return page_id, version_id


def _make_chunk(
    page_id: uuid.UUID,
    version_id: uuid.UUID,
    index: int,
    seed: float,
    chunk_hash: str | None = None,
) -> ChunkUpsert:
    return ChunkUpsert(
        id=uuid.uuid4(),
        page_version_id=version_id,
        page_id=page_id,
        chunk_index=index,
        chunk_hash=chunk_hash or f"hash-{index}",
        content_type=ChunkContentType.PROSE,
        text=f"chunk {index} text",
        token_count=3,
        embedding=_vector(seed),
    )


def test_upsert_then_search_returns_by_similarity(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id, version_id = _seed_page_version(engine)

    with session_factory() as session:
        chunks = [_make_chunk(page_id, version_id, i, seed=float(i)) for i in range(5)]
        PgVectorStore(session).upsert(chunks)
        session.commit()

    with session_factory() as session:
        results = PgVectorStore(session).search(_vector(0.0), k=3)

    assert len(results) == 3
    assert results[0].score >= results[1].score >= results[2].score
    assert results[0].text == "chunk 0 text"  # exact match ranks first


def test_retired_chunks_never_returned(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id, version_id = _seed_page_version(engine)
    chunk = _make_chunk(page_id, version_id, 0, seed=1.0)

    with session_factory() as session:
        PgVectorStore(session).upsert([chunk])
        session.commit()

    with session_factory() as session:
        PgVectorStore(session).retire([chunk.id])
        session.commit()

    with session_factory() as session:
        results = PgVectorStore(session).search(_vector(1.0), k=10)

    assert chunk.id not in {r.chunk_id for r in results}


def test_page_filter_is_applied(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id_a, version_id_a = _seed_page_version(engine)
    page_id_b, version_id_b = _seed_page_version(engine)

    with session_factory() as session:
        store = PgVectorStore(session)
        store.upsert(
            [
                _make_chunk(page_id_a, version_id_a, 0, seed=1.0, chunk_hash="a"),
                _make_chunk(page_id_b, version_id_b, 0, seed=1.0, chunk_hash="b"),
            ]
        )
        session.commit()

    with session_factory() as session:
        results = PgVectorStore(session).search(
            _vector(1.0), k=10, filters=SearchFilters(page_id=page_id_a)
        )

    assert results
    assert all(r.page_id == page_id_a for r in results)


def test_count_respects_the_active_filter(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id, version_id = _seed_page_version(engine)
    chunk = _make_chunk(page_id, version_id, 0, seed=1.0)

    with session_factory() as session:
        PgVectorStore(session).upsert([chunk])
        session.commit()

    with session_factory() as session:
        assert PgVectorStore(session).count() == 1

    with session_factory() as session:
        PgVectorStore(session).retire([chunk.id])
        session.commit()

    with session_factory() as session:
        assert PgVectorStore(session).count() == 0


def test_batch_upsert_of_1000_chunks_completes_within_budget(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id, version_id = _seed_page_version(engine)
    chunks = [
        _make_chunk(page_id, version_id, i, seed=float(i % 50), chunk_hash=f"h{i}")
        for i in range(1000)
    ]

    start = time.monotonic()
    with session_factory() as session:
        PgVectorStore(session).upsert(chunks)
        session.commit()
    elapsed = time.monotonic() - start

    assert elapsed < 30.0
    with session_factory() as session:
        assert PgVectorStore(session).count() == 1000
