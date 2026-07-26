"""Integration tests for the ``reindex`` CLI's content-reindexing path
(IMPLEMENTATION_PLAN.md Task 5.7) — real Postgres + pgvector, no network
fetch anywhere (the whole point: re-chunk/re-embed from stored versions
alone). ``embed_passages`` is monkeypatched for speed/determinism, same
pattern as tests/integration/indexing/test_pipeline.py.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

import ragcrawl.indexing.diffing as diffing_module
from ragcrawl.cli.admin import reindex_content
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.extract.schema import ExtractedPage
from ragcrawl.indexing.pipeline import index_page_version

pytestmark = pytest.mark.integration

_EMPTY_STRUCTURED_DATA = {
    "headings": [],
    "tables": [],
    "lists": [],
    "code_blocks": [],
    "metadata": {},
    "links": [],
    "publish_date": None,
}


@pytest.fixture(autouse=True)
def _fake_embedder(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_embed_passages(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[float(len(text) % 97)] + [0.0] * 383 for text in texts]

    monkeypatch.setattr(diffing_module, "embed_passages", fake_embed_passages)
    return calls


def _big_paragraph(seed: str, index: int) -> str:
    sentence = f"{seed} sentence {index} has some distinct words for token counting purposes. "
    return (sentence * 25).strip()


def _page_text(seed: str, count: int) -> str:
    return "\n\n".join(_big_paragraph(seed, i) for i in range(count))


def _seed_indexed_page(engine: Engine, clean_text: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Seeds a page with an already-indexed current version — i.e. what a
    real crawl-then-index cycle would have already left behind."""
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="reindex test", seed_urls=["https://x/page"]))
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
                id=uuid.uuid4(),
                page_id=page_id,
                version_no=1,
                raw_hash="raw1",
                clean_hash="clean1",
                clean_text=clean_text,
                word_count=len(clean_text.split()),
                language="en",
                structured_data=_EMPTY_STRUCTURED_DATA,
                is_active=True,
            )
        )
        session.flush()
        version = session.execute(
            select(PageVersion).where(PageVersion.page_id == page_id)
        ).scalar_one()
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version.id
        session.commit()

    with session_factory() as session:
        extracted = ExtractedPage(
            url="https://x/page",
            clean_text=clean_text,
            language="en",
            word_count=len(clean_text.split()),
        )
        index_page_version(session, page_id, extracted)
        session.commit()

    return page_id, job_id


def _active_chunks(engine: Engine, page_id: uuid.UUID) -> list[Chunk]:
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        return list(
            session.execute(
                select(Chunk).where(Chunk.page_id == page_id, Chunk.is_active.is_(True))
            ).scalars()
        )


def test_reindex_reproduces_the_same_chunk_count(
    engine: Engine, _fake_embedder: list[list[str]]
) -> None:
    text = _page_text("alpha", 6)
    page_id, job_id = _seed_indexed_page(engine, text)
    before = _active_chunks(engine, page_id)
    assert len(before) > 0

    summary = reindex_content(engine, job=str(job_id))

    after = _active_chunks(engine, page_id)
    assert len(after) == len(before)
    assert summary.pages == 1
    assert summary.embedded == 0  # unchanged content — every chunk reused
    assert summary.reused == len(before)


def test_force_reembeds_everything(engine: Engine, _fake_embedder: list[list[str]]) -> None:
    text = _page_text("alpha", 6)
    page_id, job_id = _seed_indexed_page(engine, text)
    before = _active_chunks(engine, page_id)
    assert len(before) > 0

    summary = reindex_content(engine, job=str(job_id), force=True)

    assert summary.pages == 1
    assert summary.reused == 0
    assert summary.embedded == len(before)
