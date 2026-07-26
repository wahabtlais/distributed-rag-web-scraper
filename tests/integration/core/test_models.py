"""Integration tests for ragcrawl.core.models (IMPLEMENTATION_PLAN.md Task 1.4).

Requires a reachable Postgres with pgvector (see docs/RUNBOOK.md).
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import (
    ChunkContentType,
    CrawlJobStatus,
    DocType,
    ErrorType,
    ExtractionStatus,
    PageState,
)
from ragcrawl.core.models import (
    Chunk,
    CrawlJob,
    DeadLetter,
    Document,
    Domain,
    EvalRun,
    Page,
    PageVersion,
    QaTrace,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return build_session_factory(engine)


def test_schema_creates_cleanly(engine: Engine) -> None:
    # The `engine` fixture already ran bootstrap_schema(); opening a
    # connection proves every table — including the pgvector- and
    # tsvector-typed columns on `chunks` — was created without error.
    with engine.connect():
        pass


def test_full_entity_graph_round_trips(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        domain = Domain(host="example.test")
        job = CrawlJob(
            id=uuid.uuid4(),
            name="test crawl",
            seed_urls=["https://example.test/"],
            status=CrawlJobStatus.RUNNING,
        )
        session.add_all([domain, job])
        session.flush()

        page = Page(
            id=uuid.uuid4(),
            job_id=job.id,
            domain_id=domain.host,
            url="https://example.test/",
            canonical_url="https://example.test/",
            url_hash="hash1",
            state=PageState.ACTIVE,
        )
        session.add(page)
        session.flush()

        version = PageVersion(
            id=uuid.uuid4(),
            page_id=page.id,
            version_no=1,
            raw_hash="raw1",
            clean_hash="clean1",
            clean_text="Hello world",
            fetched_at=datetime.now(UTC),
        )
        session.add(version)
        session.flush()
        page.current_version_id = version.id

        document = Document(
            id=uuid.uuid4(),
            page_version_id=version.id,
            url="https://example.test/doc.pdf",
            doc_type=DocType.PDF,
            content_hash="dochash1",
            extraction_status=ExtractionStatus.SUCCESS,
        )
        chunk = Chunk(
            id=uuid.uuid4(),
            page_version_id=version.id,
            page_id=page.id,
            chunk_index=0,
            chunk_hash="chunkhash1",
            content_type=ChunkContentType.PROSE,
            text="Hello world",
            token_count=2,
            embedding=[0.0] * 384,
        )
        dead_letter = DeadLetter(
            id=uuid.uuid4(),
            task_name="fetch_page",
            payload={"page_id": str(page.id)},
            domain_id=domain.host,
            job_id=job.id,
            error_type=ErrorType.TRANSIENT_NETWORK,
            error_message="timeout",
        )
        qa_trace = QaTrace(id=uuid.uuid4(), query="What is example.test?")
        eval_run = EvalRun(
            id=uuid.uuid4(),
            golden_set_version="v1",
            recall_at_5=0.9,
            mrr=0.8,
            hit_rate=0.9,
            mean_latency_ms=120.0,
            config={"mode": "hybrid", "k": 5, "reranker_enabled": True},
        )

        session.add_all([document, chunk, dead_letter, qa_trace, eval_run])
        session.commit()

        page_id, chunk_id, dl_id, trace_id, run_id = (
            page.id,
            chunk.id,
            dead_letter.id,
            qa_trace.id,
            eval_run.id,
        )

    with session_factory() as session:
        fetched_page = session.get(Page, page_id)
        assert fetched_page is not None
        assert fetched_page.current_version_id == version.id
        assert session.get(Chunk, chunk_id) is not None
        assert session.get(DeadLetter, dl_id) is not None
        assert session.get(QaTrace, trace_id) is not None
        assert session.get(EvalRun, run_id) is not None


def test_pages_unique_job_id_url_hash(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        domain = Domain(host="dupe.test")
        job = CrawlJob(id=uuid.uuid4(), name="dupe job", seed_urls=["https://dupe.test/"])
        session.add_all([domain, job])
        session.flush()

        session.add(
            Page(
                id=uuid.uuid4(),
                job_id=job.id,
                domain_id=domain.host,
                url="https://dupe.test/a",
                canonical_url="https://dupe.test/a",
                url_hash="same-hash",
            )
        )
        session.commit()

        session.add(
            Page(
                id=uuid.uuid4(),
                job_id=job.id,
                domain_id=domain.host,
                url="https://dupe.test/b",
                canonical_url="https://dupe.test/b",
                url_hash="same-hash",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_page_versions_unique_page_id_version_no(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        domain = Domain(host="ver.test")
        job = CrawlJob(id=uuid.uuid4(), name="ver job", seed_urls=["https://ver.test/"])
        session.add_all([domain, job])
        session.flush()

        page = Page(
            id=uuid.uuid4(),
            job_id=job.id,
            domain_id=domain.host,
            url="https://ver.test/",
            canonical_url="https://ver.test/",
            url_hash="ver-hash",
        )
        session.add(page)
        session.flush()

        session.add(
            PageVersion(
                id=uuid.uuid4(), page_id=page.id, version_no=1, raw_hash="r1", clean_hash="c1"
            )
        )
        session.commit()

        session.add(
            PageVersion(
                id=uuid.uuid4(), page_id=page.id, version_no=1, raw_hash="r2", clean_hash="c2"
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
