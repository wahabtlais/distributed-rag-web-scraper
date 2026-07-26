"""Integration tests for index bootstrap and tuning (IMPLEMENTATION_PLAN.md
Task 5.5) — real Postgres + pgvector.

The DoD is explicit: ``EXPLAIN`` must confirm the planner actually uses the
HNSW index for a KNN query, not just that the index exists (a sequential
scan would silently destroy retrieval latency at real corpus sizes).
``enable_seqscan`` is turned off for that one test to make the assertion
deterministic regardless of this table's small test-time row count — if
the HNSW index were missing or malformed, Postgres has no other index that
can satisfy the ``ORDER BY`` and the plan would still show a seq scan.
"""

import random
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ragcrawl.core.db import build_session_factory, rebuild_vector_index
from ragcrawl.core.enums import ChunkContentType, PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion

pytestmark = pytest.mark.integration


def _seed_page_version(engine: Engine) -> tuple[uuid.UUID, uuid.UUID]:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    version_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="index test", seed_urls=["https://x/page"]))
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


def test_hnsw_and_gin_indexes_exist_after_bootstrap(engine: Engine) -> None:
    with engine.connect() as conn:
        names = {
            row[0]
            for row in conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE tablename = 'chunks'")
            )
        }

    assert "ix_chunks_embedding_hnsw" in names
    assert "ix_chunks_tsv_gin" in names


def test_rebuild_vector_index_drops_and_recreates_it(engine: Engine) -> None:
    rebuild_vector_index(engine)

    with engine.connect() as conn:
        names = {
            row[0]
            for row in conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE tablename = 'chunks'")
            )
        }

    assert "ix_chunks_embedding_hnsw" in names


def test_explain_shows_hnsw_index_used_for_knn_query(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id, version_id = _seed_page_version(engine)
    rng = random.Random(0)

    with session_factory() as session:
        session.add_all(
            Chunk(
                id=uuid.uuid4(),
                page_version_id=version_id,
                page_id=page_id,
                chunk_index=i,
                chunk_hash=f"h{i}",
                content_type=ChunkContentType.PROSE,
                text=f"chunk {i}",
                token_count=2,
                embedding=[rng.random() for _ in range(384)],
            )
            for i in range(200)
        )
        session.commit()

    query_vector = "[" + ",".join("0.0" for _ in range(384)) + "]"
    with engine.connect() as conn:
        # At this table's test-time row count (200), the planner can cheaply
        # satisfy the query via the (page_id, is_active) index plus an
        # explicit sort — a fine plan at this scale, but not the plan real
        # corpora need. Disabling bitmap scans and sort as well as seq scan
        # removes every alternative except the HNSW index scan, proving it
        # is structurally usable for this exact query shape.
        conn.execute(text("SET enable_seqscan = off"))
        conn.execute(text("SET enable_bitmapscan = off"))
        conn.execute(text("SET enable_sort = off"))
        conn.execute(text("ANALYZE chunks"))
        conn.commit()  # ANALYZE's stats and the SETs are otherwise undone on rollback
        plan = "\n".join(
            row[0]
            for row in conn.execute(
                text(
                    "EXPLAIN SELECT id FROM chunks WHERE is_active = true "
                    f"ORDER BY embedding <=> '{query_vector}'::vector LIMIT 10"
                )
            )
        )

    assert "ix_chunks_embedding_hnsw" in plan
