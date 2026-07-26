"""Incremental and versioning E2E test (IMPLEMENTATION_PLAN.md Task 9.3) —
the highest-value test in the suite per its own DoD: proves change
detection by asserting an actual embedding-call *count*, not just that
search "still works."

Crawl a single fixture item page -> recrawl it unchanged (assert zero new
versions, Tier 1/2 short-circuited before extraction ever runs) -> mutate
the page's content on disk -> recrawl again (assert exactly one new
version and exactly one batched embedding call) -> assert the retired
chunk is no longer reachable from hybrid search.
"""

import time
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

import ragcrawl.indexing.diffing as diffing_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.rag.retrieval import RetrievalFilters, hybrid_search
from ragcrawl.tasks.fetch import admit_seed_urls, fetch_page
from tests.fixtures.generate_site import mutate_item

pytestmark = pytest.mark.e2e

_ITEM_ID = 1
_TIMEOUT_SECONDS = 30


@pytest.fixture
def embed_call_counter(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[list[str]]]:
    """Counts real calls to ``diff_and_embed``'s batched embedder — wraps
    the genuine implementation (still computes real vectors) rather than
    replacing it, so this stays an assertion about *how many times* the
    real pipeline embeds, not a mock standing in for it."""
    calls: list[list[str]] = []
    real_embed_passages = diffing_module.embed_passages

    def _counting_embed_passages(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return real_embed_passages(texts)

    monkeypatch.setattr(diffing_module, "embed_passages", _counting_embed_passages)
    return calls


def _wait_for_page_version(
    engine: Engine, page_id: uuid.UUID, *, expected_version_no: int, timeout: float
) -> PageVersion:
    session_factory = build_session_factory(engine)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            page = session.get(Page, page_id)
            if page is not None and page.current_version_id is not None:
                version = session.get(PageVersion, page.current_version_id)
                if version is not None and version.version_no >= expected_version_no:
                    return version
        time.sleep(0.2)
    raise AssertionError(f"page {page_id} never reached version_no={expected_version_no}")


def _wait_for_fetch_to_settle(
    engine: Engine, job_id: uuid.UUID, page_id: uuid.UUID, *, expected_fetched: int, timeout: float
) -> Page:
    """Waits for *this specific* fetch to complete, not just for the page
    to be in some settled-looking state — ``page.state`` alone can't tell
    "already settled from a previous fetch" apart from "settled just now",
    since a recrawl reuses the same page row and can legitimately settle
    back into the same state value it already had. ``crawl_jobs.fetched``
    increments exactly once per completed fetch attempt (both the
    ``_handle_success`` and ``_handle_not_modified`` paths bump it), so
    waiting for it to reach a specific count is what actually proves the
    Nth fetch, not just some earlier one, has finished.
    """
    session_factory = build_session_factory(engine)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            job = session.get(CrawlJob, job_id)
            if job is not None and job.fetched >= expected_fetched:
                # A brief settle window: the async process_page ->
                # write_version -> embed chain (for the changed path) can
                # still be in flight for a moment after `fetched` bumps.
                time.sleep(1.0)
                return session.get(Page, page_id)  # type: ignore[return-value]
        time.sleep(0.2)
    raise AssertionError(
        f"page {page_id} did not reach fetched={expected_fetched} within {timeout}s"
    )


def test_incremental_recrawl_detects_change_and_reembeds_exactly_once(
    engine: Engine,
    celery_session_worker,
    fixture_site: str,
    embed_call_counter: list[list[str]],
) -> None:
    host = fixture_site.split("//", 1)[1]
    url = f"{fixture_site}/items/item-{_ITEM_ID:04d}.html"
    job_id = uuid.uuid4()

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(Domain(host=host, max_rps=50.0, max_concurrency=10))
        session.add(CrawlJob(id=job_id, name="e2e incremental", seed_urls=[url], max_depth=0))
        session.commit()

    # --- First crawl: creates version 1 ----------------------------------
    admit_seed_urls(str(job_id), [url])
    with session_factory() as session:
        page = session.execute(select(Page).where(Page.job_id == job_id)).scalar_one()
        page_id = page.id
    _wait_for_fetch_to_settle(engine, job_id, page_id, expected_fetched=1, timeout=_TIMEOUT_SECONDS)
    _wait_for_page_version(engine, page_id, expected_version_no=1, timeout=_TIMEOUT_SECONDS)

    with session_factory() as session:
        version_count = session.execute(
            select(PageVersion).where(PageVersion.page_id == page_id)
        ).scalars()
        assert len(list(version_count)) == 1
    assert len(embed_call_counter) == 1, "the first version must embed exactly once"
    embed_call_counter.clear()

    # --- Recrawl, unchanged: Tier 1/2 short-circuit, zero new versions ---
    fetch_page.apply_async(kwargs={"page_id": str(page_id), "url": url, "job_id": str(job_id)})
    _wait_for_fetch_to_settle(engine, job_id, page_id, expected_fetched=2, timeout=_TIMEOUT_SECONDS)

    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.state == PageState.UNCHANGED
        versions_after_unchanged = list(
            session.execute(select(PageVersion).where(PageVersion.page_id == page_id)).scalars()
        )
    assert len(versions_after_unchanged) == 1, "an unchanged recrawl must not create a new version"
    assert embed_call_counter == [], "an unchanged recrawl must never reach the embedder at all"

    # --- Mutate the fixture, then recrawl: exactly one new version, ------
    # exactly one batched embedding call ----------------------------------
    mutate_item(_ITEM_ID)
    fetch_page.apply_async(kwargs={"page_id": str(page_id), "url": url, "job_id": str(job_id)})
    new_version = _wait_for_page_version(
        engine, page_id, expected_version_no=2, timeout=_TIMEOUT_SECONDS
    )

    assert "was rewritten by the incremental-crawl E2E test" in (new_version.clean_text or "")
    assert len(embed_call_counter) == 1, (
        f"expected exactly one batched embed call after the real content change, "
        f"got {len(embed_call_counter)}"
    )

    with session_factory() as session:
        all_versions = list(
            session.execute(select(PageVersion).where(PageVersion.page_id == page_id)).scalars()
        )
        assert len(all_versions) == 2

        # --- The old chunk is retired and unreachable from search --------
        old_chunk = session.execute(
            select(Chunk).where(Chunk.page_id == page_id, Chunk.page_version_id != new_version.id)
        ).scalar_one()
        assert old_chunk.is_active is False

        results = hybrid_search(
            session,
            f"FIXTURE-ITEM-{_ITEM_ID:04d}",
            mode="keyword",
            filters=RetrievalFilters(domain=host),
        )
    assert all(r.chunk_id != str(old_chunk.id) for r in results)
