"""Integration tests for ragcrawl.tasks.render (IMPLEMENTATION_PLAN.md Task 2.13).

A real Celery worker thread + a real Chromium instance render an actual
fixture page served over local HTTP (reusing
tests/integration/fetcher/fixtures/, the same fixture Task 2.11's own
tests render). ragcrawl.tasks.render's own "enqueue process_page" call is
intercepted so this test doesn't depend on process_page (Phase 3)
existing yet.
"""

import http.server
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from sqlalchemy.engine import Engine

import ragcrawl.tasks.render as render_module
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, Domain, Page
from ragcrawl.fetcher.render import _manager
from ragcrawl.tasks.app import app
from ragcrawl.tasks.render import render_page

pytestmark = pytest.mark.integration

app.conf.task_routes["ragcrawl.tasks.render.render_page"] = {"queue": "q.render"}
app.conf.task_routes["ragcrawl.tasks.process.process_page"] = {"queue": "q.process"}

_FIXTURES_DIR = Path(__file__).parent.parent / "fetcher" / "fixtures"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, directory=str(_FIXTURES_DIR), **kwargs)  # type: ignore[arg-type]

    def log_message(self, format: str, *args: object) -> None:
        pass


@app.task(name="tests.render.close_browser")
def _close_browser_task() -> None:
    _manager().close()
    _manager.cache_clear()


app.conf.task_routes["tests.render.close_browser"] = {"queue": "q.render"}


@pytest.fixture
def fixture_server(celery_session_worker) -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
    # Playwright's sync API is thread-affine: closing a browser from a
    # different thread than the one that created it crashes
    # (greenlet.error: "Cannot switch to a different thread"). render_page
    # creates its browser inside celery_session_worker's own thread, so
    # the close has to run there too — dispatched as a task, not called
    # directly from this (the main pytest) thread.
    _close_browser_task.apply_async().get(timeout=10)


def _seed_job_and_page(engine: Engine, job_id: uuid.UUID, url: str, host: str) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="render test", seed_urls=[url]))
        session.add(Domain(host=host))
        session.commit()
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash="deadbeef",
                state=PageState.DISCOVERED,
            )
        )
        session.commit()
    return page_id


def test_render_page_produces_content_and_enqueues_process(
    engine: Engine, celery_session_worker, monkeypatch: pytest.MonkeyPatch, fixture_server: str
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        render_module, "_enqueue_next_stage", lambda name, kwargs: sent.append((name, kwargs))
    )
    url = f"{fixture_server}/render_page.html"
    host = urlsplit(url).netloc
    job_id = uuid.uuid4()
    page_id = _seed_job_and_page(engine, job_id, url, host)

    result = render_page.apply_async(
        kwargs={"page_id": str(page_id), "job_id": str(job_id), "url": url}
    )
    result.get(timeout=15)

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        page = session.get(Page, page_id)
        assert page.state == PageState.ACTIVE

    assert len(sent) == 1
    name, kwargs = sent[0]
    assert name == "ragcrawl.tasks.process.process_page"
    assert "rendered by chromium" in kwargs["raw_html"]
    assert kwargs["page_id"] == str(page_id)
