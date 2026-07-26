"""End-to-end pipeline test (IMPLEMENTATION_PLAN.md Task 9.2): seeds a real
crawl against the local nginx fixture site and proves the whole chain —
fetch, JS rendering, robots compliance, versioning, indexing, hybrid
search, and a cited RAG answer — using nothing mocked below the crawl
job's own admission call.

Real Postgres/Redis (docs/RUNBOOK.md), a real Celery worker consuming
every queue (``tests/e2e/conftest.py``), a real Playwright render pass for
the JS page, and a real local Ollama call for ``/ask`` (no Anthropic/
OpenAI key required — ``ragcrawl.rag.llm.factory`` falls back to Ollama,
same pattern as ``tests/integration/rag/test_engine.py``).
"""

import time
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState, RenderPolicy
from ragcrawl.core.models import Chunk, CrawlJob, Domain, Page, PageVersion
from ragcrawl.rag.engine import ask
from ragcrawl.rag.retrieval import RetrievalFilters, hybrid_search
from ragcrawl.tasks.fetch import admit_seed_urls

pytestmark = pytest.mark.e2e

_CRAWL_TIMEOUT_SECONDS = 180
# depth 0 = index; depth 1 = its direct links (listing/page-1, js/app,
# tables, pdf-link, malformed, private[denied]); depth 2 = items 1-9 +
# listing/page-2 + the linked PDF — a small, fast, but genuine slice of
# the ~600-page site that still exercises pagination discovery, JS
# rendering, malformed HTML, and robots compliance.
_MAX_DEPTH = 2


def _seed_fast_domain(engine: Engine, host: str) -> None:
    """The fixture's own robots.txt sets ``Crawl-delay: 0``, so nothing
    stops a fast crawl except the ``domains`` row's own default
    ``max_rps=1.0`` (Task 7.7's own DoD note that this default is never
    overridden by robots.txt) — pre-seed a fast policy so this test isn't
    bottlenecked by politeness defaults meant for real, unknown sites."""
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        if session.get(Domain, host) is None:
            session.add(Domain(host=host, max_rps=50.0, max_concurrency=10))
            session.commit()


def _start_crawl(engine: Engine, base_url: str, host: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(
            CrawlJob(
                id=job_id,
                name="e2e full pipeline",
                seed_urls=[f"{base_url}/"],
                max_depth=_MAX_DEPTH,
                render_policy=RenderPolicy.ALWAYS,
            )
        )
        session.commit()
    admit_seed_urls(str(job_id), [f"{base_url}/"])
    return job_id


def _wait_for_crawl_to_settle(
    engine: Engine, job_id: uuid.UUID, *, min_terminal: int, timeout: float
) -> CrawlJob:
    session_factory = build_session_factory(engine)
    deadline = time.monotonic() + timeout
    last_terminal = -1
    stable_since = time.monotonic()
    while time.monotonic() < deadline:
        with session_factory() as session:
            job = session.get(CrawlJob, job_id)
            assert job is not None
            terminal = job.fetched + job.failed + job.skipped_robots
            in_flight_states = (PageState.DISCOVERED, PageState.QUEUED)
            queued_or_discovered = session.execute(
                select(func.count())
                .select_from(Page)
                .where(Page.job_id == job_id, Page.state.in_(in_flight_states))
            ).scalar_one()

        if terminal != last_terminal:
            last_terminal = terminal
            stable_since = time.monotonic()
        # "Settled" = nothing left in flight and the terminal count hasn't
        # moved for a couple of seconds (a brief quiet window, since new
        # pages can still be mid-discovery even when the queue snapshot
        # above briefly reads zero).
        if (
            terminal >= min_terminal
            and queued_or_discovered == 0
            and time.monotonic() - stable_since > 2.0
        ):
            with session_factory() as session:
                return session.get(CrawlJob, job_id)  # type: ignore[return-value]
        time.sleep(0.5)

    raise AssertionError(
        f"crawl job {job_id} did not settle within {timeout}s "
        f"(last terminal={last_terminal}, min required={min_terminal})"
    )


def test_full_pipeline_from_crawl_to_cited_answer(
    engine: Engine, celery_session_worker, fixture_site: str
) -> None:
    host = fixture_site.split("//", 1)[1]
    _seed_fast_domain(engine, host)
    job_id = _start_crawl(engine, fixture_site, host)

    job = _wait_for_crawl_to_settle(engine, job_id, min_terminal=10, timeout=_CRAWL_TIMEOUT_SECONDS)

    # --- Pages fetched, at meaningful scale for this bounded slice -------
    assert job.fetched >= 10

    # --- robots-disallowed skipped ---------------------------------------
    assert job.skipped_robots >= 1

    # skipped_robots is the actual proof of robots-txt compliance here, not
    # "no Page row for /private/secret.html" — admission's ROBOTS_DENIED
    # branch returns *before* a Page row is ever created (see
    # ragcrawl.frontier.admission.admit / ragcrawl.tasks.fetch.
    # admit_and_enqueue), so that row's absence would be true even if
    # discovery itself had failed to find the link at all. skipped_robots
    # only increments on the one path that matters: a URL that *was*
    # discovered (it's linked from the fixture's index page) and then
    # specifically denied by robots.txt.

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        # --- versions created, chunks indexed ----------------------------
        # Explicit onclause: Page<->PageVersion has two FK paths
        # (PageVersion.page_id, and Page.current_version_id), so a bare
        # .join() is ambiguous.
        version_count = session.execute(
            select(func.count())
            .select_from(PageVersion)
            .join(Page, PageVersion.page_id == Page.id)
            .where(Page.job_id == job_id)
        ).scalar_one()
        assert version_count >= 10

        chunk_count = session.execute(
            select(func.count())
            .select_from(Chunk)
            .join(Page, Chunk.page_id == Page.id)
            .where(Page.job_id == job_id)
        ).scalar_one()
        assert chunk_count >= 10

        # --- JS page rendered -------------------------------------------
        js_page = session.execute(
            select(Page).where(Page.job_id == job_id, Page.url.like("%/js/app.html"))
        ).scalar_one_or_none()
        assert js_page is not None, "the JS-rendered fixture page was never fetched"
        js_version = session.get(PageVersion, js_page.current_version_id)
        assert js_version is not None
        assert "FIXTURE-JS-SENTINEL" in (js_version.clean_text or ""), (
            "rendered content missing — a plain (unrendered) fetch would never see this text, "
            "since it's only assembled by the page's own JavaScript"
        )

        # --- /search returns results --------------------------------------
        results = hybrid_search(
            session, "FIXTURE-ITEM-0001", mode="hybrid", filters=RetrievalFilters(domain=host)
        )
        assert len(results) > 0
        assert any("FIXTURE-ITEM-0001" in r.text for r in results)

    # --- /ask returns an answer with citations resolving to fixture URLs -
    with session_factory() as session:
        result = _run_ask(session, "What is item 0001's unique identifier?", host)

    assert not result.refused, f"unexpectedly refused: {result.answer}"
    assert len(result.citations) > 0
    assert all(citation.url.startswith(fixture_site) for citation in result.citations)


def _run_ask(session, query: str, host: str):
    import asyncio

    return asyncio.run(ask(session, query, mode="hybrid", filters=RetrievalFilters(domain=host)))
