"""Integration tests for ragcrawl.indexing.pipeline (IMPLEMENTATION_PLAN.md
Task 5.6) — real Postgres + pgvector. ``embed_passages`` is monkeypatched
(same pattern as tests/unit/indexing/test_diffing.py) so these tests are
about the pipeline's own orchestration — chunk -> diff -> embed -> upsert
-> activate, and the failure-leaves-old-version-untouched guarantee — not
embedding quality (Task 5.2) or diff logic in isolation (Task 5.3).
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import ragcrawl.indexing.diffing as diffing_module
import ragcrawl.indexing.store as store_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.extract.schema import ExtractedPage
from ragcrawl.indexing.pipeline import index_page_version

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _fake_embedder(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_embed_passages(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[float(len(text) % 97)] + [0.0] * 383 for text in texts]

    monkeypatch.setattr(diffing_module, "embed_passages", fake_embed_passages)
    return calls


def _seed_page(engine: Engine) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="pipeline test", seed_urls=["https://x/page"]))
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
    return page_id


def _create_version(
    session: Session, page_id: uuid.UUID, version_no: int, clean_text: str
) -> uuid.UUID:
    """Just enough of write_version's own behavior for these tests: a new
    PageVersion row plus pages.current_version_id pointed at it. Committed
    on its own, matching real production timing — write_version's own
    transaction always commits well before index_version ever runs."""
    version_id = uuid.uuid4()
    session.add(
        PageVersion(
            id=version_id,
            page_id=page_id,
            version_no=version_no,
            raw_hash=f"raw{version_no}",
            clean_hash=f"clean{version_no}",
            clean_text=clean_text,
            is_active=True,
        )
    )
    page = session.get(Page, page_id)
    assert page is not None
    page.current_version_id = version_id
    session.commit()
    return version_id


def _extracted_page(clean_text: str) -> ExtractedPage:
    return ExtractedPage(
        url="https://x/page",
        clean_text=clean_text,
        language="en",
        word_count=len(clean_text.split()),
    )


def _big_paragraph(seed: str, index: int) -> str:
    # Each paragraph alone sits comfortably above the chunker's merge floor
    # and below its target ceiling, so packing puts ~one paragraph per
    # chunk rather than merging several together or splitting one apart.
    sentence = f"{seed} sentence {index} has some distinct words for token counting purposes. "
    return (sentence * 25).strip()


def _page_text(seed: str, count: int) -> str:
    return "\n\n".join(_big_paragraph(seed, i) for i in range(count))


def _active_chunks(session_factory, page_id: uuid.UUID) -> list[Chunk]:
    with session_factory() as session:
        return list(
            session.execute(
                select(Chunk).where(Chunk.page_id == page_id, Chunk.is_active.is_(True))
            ).scalars()
        )


def test_full_index_embeds_and_activates_every_chunk(
    engine: Engine, _fake_embedder: list[list[str]]
) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)
    text = _page_text("alpha", 10)

    with session_factory() as session:
        version_id = _create_version(session, page_id, 1, text)
        result = index_page_version(session, page_id, _extracted_page(text))
        session.commit()

    assert result.reused_count == 0
    assert result.retired_count == 0
    assert result.embedded_count > 0

    chunks = _active_chunks(session_factory, page_id)
    assert len(chunks) == result.embedded_count
    assert all(c.page_version_id == version_id for c in chunks)
    assert all(c.embedding is not None for c in chunks)


def test_incremental_reindex_reuses_vectors_for_unchanged_chunks(
    engine: Engine, _fake_embedder: list[list[str]]
) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)
    text_v1 = _page_text("alpha", 10)

    with session_factory() as session:
        _create_version(session, page_id, 1, text_v1)
        index_page_version(session, page_id, _extracted_page(text_v1))
        session.commit()
    _fake_embedder.clear()

    # Edit exactly one paragraph — the other nine are untouched.
    paragraphs = text_v1.split("\n\n")
    paragraphs[5] = "A completely different, edited paragraph goes here instead of the original."
    text_v2 = "\n\n".join(paragraphs)

    with session_factory() as session:
        version2_id = _create_version(session, page_id, 2, text_v2)
        result = index_page_version(session, page_id, _extracted_page(text_v2))
        session.commit()

    assert result.embedded_count > 0
    assert result.reused_count > 0
    assert result.reused_count >= result.embedded_count  # most of the page was untouched

    active = _active_chunks(session_factory, page_id)
    assert all(c.page_version_id == version2_id for c in active)
    with session_factory() as session:
        inactive_count = len(
            list(
                session.execute(
                    select(Chunk).where(Chunk.page_id == page_id, Chunk.is_active.is_(False))
                ).scalars()
            )
        )
    assert inactive_count == result.retired_count  # every v1 chunk retired


def test_mid_pipeline_failure_leaves_the_old_version_fully_queryable(
    engine: Engine, _fake_embedder: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)
    text_v1 = _page_text("alpha", 5)

    with session_factory() as session:
        version1_id = _create_version(session, page_id, 1, text_v1)
        index_page_version(session, page_id, _extracted_page(text_v1))
        session.commit()

    active_before = _active_chunks(session_factory, page_id)
    assert len(active_before) > 0

    def _boom(self: object, chunk_ids: list[uuid.UUID]) -> None:
        raise RuntimeError("simulated mid-pipeline failure")

    monkeypatch.setattr(store_module.PgVectorStore, "retire", _boom)

    text_v2 = _page_text("beta", 5)  # a fully different page
    with session_factory() as session:
        _create_version(session, page_id, 2, text_v2)
        with pytest.raises(RuntimeError, match="simulated mid-pipeline failure"):
            index_page_version(session, page_id, _extracted_page(text_v2))
        session.rollback()

    active_after = _active_chunks(session_factory, page_id)
    assert {c.id for c in active_after} == {c.id for c in active_before}
    assert all(c.page_version_id == version1_id for c in active_after)
