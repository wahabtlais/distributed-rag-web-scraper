"""Integration tests for ragcrawl.tasks.process (IMPLEMENTATION_PLAN.md Task 3.7).

``admit_and_enqueue`` is monkeypatched for the "discovers and enqueues
links" assertion — real admission (robots.txt fetch, dedupe) against a
link's fabricated test domain would need real network access; Task 2.6's
own tests already cover admission's correctness.
"""

import time
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

import ragcrawl.tasks.process as process_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, DeadLetter, Domain, Page
from ragcrawl.tasks.app import app
from ragcrawl.tasks.process import process_page

pytestmark = pytest.mark.integration

app.conf.task_routes["ragcrawl.tasks.process.process_page"] = {"queue": "q.process"}
app.conf.task_routes["ragcrawl.tasks.index.index_version"] = {"queue": "q.embed"}

_RAW_HTML = (
    "<html><head><title>Test Page</title></head><body><article>"
    "<h1>Test Page</h1>"
    f"<p>{'Real content for the extraction pipeline to chew on. ' * 20}</p>"
    '</article><a href="/other-page">Discovered Link</a></body></html>'
)


def _seed_job_and_page(
    engine: Engine, job_id: uuid.UUID, page_id: uuid.UUID, url: str, host: str
) -> None:
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="process test", seed_urls=[url]))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash="deadbeef",
                depth=0,
                state=PageState.QUEUED,
            )
        )
        session.commit()


def test_process_page_produces_validated_result_and_enqueues_links(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    url = f"https://{host}/page"
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()
    _seed_job_and_page(engine, job_id, page_id, url, host)

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        process_module, "_enqueue_next_stage", lambda name, kwargs: sent.append((name, kwargs))
    )
    admitted: list[tuple[str, int, str | None]] = []
    monkeypatch.setattr(
        process_module,
        "_admit_and_enqueue_link",
        lambda job_id, link, *, depth, discovered_from_page_id: admitted.append(
            (link, depth, discovered_from_page_id)
        ),
    )

    result = process_page.apply_async(
        kwargs={
            "page_id": str(page_id),
            "job_id": str(job_id),
            "url": url,
            "raw_html": _RAW_HTML,
            "raw_hash": "abc123",
        }
    )
    result.get(timeout=10)

    assert len(sent) == 1
    name, kwargs = sent[0]
    assert name == "ragcrawl.tasks.index.index_version"
    assert "Real content for the extraction" in kwargs["extracted_page"]["clean_text"]

    assert admitted == [(f"https://{host}/other-page", 1, str(page_id))]

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.state == PageState.ACTIVE


def test_max_pages_reached_stops_discovering_new_links(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ARCHITECTURE.md's "resource exhaustion" mitigations name "max pages
    # per job" explicitly — this is the one place that cap is enforced
    # (see ``_enqueue_discovered_links``). max_pages=1 and exactly one Page
    # row already existing (the one process_page is running for) means the
    # cap is already met before this call even runs.
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    url = f"https://{host}/page"
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="max_pages test", seed_urls=[url], max_pages=1))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash="deadbeef",
                depth=0,
                state=PageState.QUEUED,
            )
        )
        session.commit()

    monkeypatch.setattr(process_module, "_enqueue_next_stage", lambda name, kwargs: None)
    admitted: list[str] = []
    monkeypatch.setattr(
        process_module,
        "_admit_and_enqueue_link",
        lambda job_id, link, *, depth, discovered_from_page_id: admitted.append(link),
    )

    result = process_page.apply_async(
        kwargs={
            "page_id": str(page_id),
            "job_id": str(job_id),
            "url": url,
            "raw_html": _RAW_HTML,
            "raw_hash": "abc123",
        }
    )
    result.get(timeout=10)

    assert admitted == []


def test_validation_failure_dead_letters_with_payload(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ragcrawl.extract.boilerplate import BoilerplateResult, ExtractionStrategy

    host = f"example-{uuid.uuid4().hex[:8]}.test"
    url = f"https://{host}/page"
    job_id = uuid.uuid4()
    page_id = uuid.uuid4()
    _seed_job_and_page(engine, job_id, page_id, url, host)

    # Forces clean_text="" past extraction, so ExtractedPage's min_length
    # validator rejects it deterministically.
    empty_result = BoilerplateResult(text="", headings=[], strategy=ExtractionStrategy.TRAFILATURA)
    monkeypatch.setattr(process_module, "extract_main_content", lambda html: empty_result)

    result = process_page.apply_async(
        kwargs={
            "page_id": str(page_id),
            "job_id": str(job_id),
            "url": url,
            "raw_html": _RAW_HTML,
            "raw_hash": "abc123",
        }
    )
    with pytest.raises(Exception, match="clean_text"):
        result.get(timeout=10)

    session_factory = build_session_factory(engine)
    dead_letter = _wait_for_dead_letter(session_factory, job_id)
    assert dead_letter.task_name == "ragcrawl.tasks.process.process_page"
    assert dead_letter.payload["kwargs"]["page_id"] == str(page_id)


def _wait_for_dead_letter(session_factory, job_id: uuid.UUID, timeout: float = 5.0) -> DeadLetter:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            dead_letter = session.execute(
                select(DeadLetter).where(DeadLetter.job_id == job_id)
            ).scalar_one_or_none()
        if dead_letter is not None:
            return dead_letter
        time.sleep(0.1)
    raise AssertionError(f"no dead_letters row for job_id={job_id} within {timeout}s")
