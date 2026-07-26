"""Integration tests for ragcrawl.versioning.writer (IMPLEMENTATION_PLAN.md
Task 4.3) — the correctness core of versioning, so these run against real
Postgres to actually exercise row-level locking under concurrency.
"""

import threading
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, Domain, Page, PageVersion
from ragcrawl.versioning.writer import write_version

pytestmark = pytest.mark.integration


def _seed_page(engine: Engine) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="writer test", seed_urls=["https://x/page"]))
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
                state=PageState.DISCOVERED,
            )
        )
        session.commit()
    return page_id


def _write(session, page_id: uuid.UUID, clean_hash: str, text: str = "content"):
    return write_version(
        session,
        page_id,
        raw_hash=f"raw-{clean_hash}",
        clean_hash=clean_hash,
        raw_html="<html></html>",
        title="Title",
        clean_text=text,
        structured_data=None,
        word_count=len(text.split()),
        language="en",
    )


def test_first_crawl_creates_v1(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)

    with session_factory() as session:
        result = _write(session, page_id, "hash-1")
        session.commit()
        version_id = result.version.id

    assert result.created is True
    assert result.version_no == 1

    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.current_version_id == version_id
        version = session.get(PageVersion, version_id)
        assert version.is_active is True


def test_unchanged_recrawl_creates_nothing(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)

    with session_factory() as session:
        _write(session, page_id, "same-hash")
        session.commit()

    with session_factory() as session:
        result = _write(session, page_id, "same-hash")
        session.commit()

    assert result.created is False

    with session_factory() as session:
        count = session.execute(
            select(func.count()).select_from(PageVersion).where(PageVersion.page_id == page_id)
        ).scalar_one()
    assert count == 1


def test_changed_recrawl_creates_v2_and_deactivates_v1(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)

    with session_factory() as session:
        v1 = _write(session, page_id, "hash-1", text="version one")
        session.commit()
        v1_id = v1.version.id

    with session_factory() as session:
        v2 = _write(session, page_id, "hash-2", text="version two")
        session.commit()
        v2_id = v2.version.id

    assert v2.created is True
    assert v2.version_no == 2
    assert v2.version.diff_from_previous is not None
    assert "version two" in v2.version.diff_from_previous

    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.current_version_id == v2_id
        assert session.get(PageVersion, v1_id).is_active is False
        assert session.get(PageVersion, v2_id).is_active is True


def test_concurrent_writes_result_in_exactly_one_active_version(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)
    errors: list[Exception] = []

    def _writer(clean_hash: str) -> None:
        try:
            with session_factory() as session:
                _write(session, page_id, clean_hash, text=f"text-{clean_hash}")
                session.commit()
        except Exception as exc:  # pragma: no cover - failure path surfaced via `errors`
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(f"hash-{i}",)) for i in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []

    with session_factory() as session:
        total = session.execute(
            select(func.count()).select_from(PageVersion).where(PageVersion.page_id == page_id)
        ).scalar_one()
        active = session.execute(
            select(func.count())
            .select_from(PageVersion)
            .where(PageVersion.page_id == page_id, PageVersion.is_active.is_(True))
        ).scalar_one()

    assert total == 5  # all 5 distinct hashes really did create a version each
    assert active == 1  # but exactly one is ever active, even under concurrency


def test_mid_transaction_failure_leaves_the_old_version_active(engine: Engine) -> None:
    session_factory = build_session_factory(engine)
    page_id = _seed_page(engine)

    with session_factory() as session:
        v1 = _write(session, page_id, "hash-1")
        session.commit()
        v1_id = v1.version.id

    session = session_factory()
    try:
        _write(session, page_id, "hash-2")
        session.rollback()  # simulates a crash before commit
    finally:
        session.close()

    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.current_version_id == v1_id
        assert session.get(PageVersion, v1_id).is_active is True
        count = session.execute(
            select(func.count()).select_from(PageVersion).where(PageVersion.page_id == page_id)
        ).scalar_one()
    assert count == 1  # the uncommitted v2 never persisted
