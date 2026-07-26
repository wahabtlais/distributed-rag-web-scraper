"""Chaos test: worker crash mid-crawl (IMPLEMENTATION_PLAN.md Task 2.17,
ARCHITECTURE.md §9.4, F11). This test *is* the fault-tolerance proof — it
runs against the real Docker Compose stack, not mocks.

What this proves: `task_acks_late=True` + `task_reject_on_worker_lost=True`
(Task 1.10) means a SIGKILLed fetch-worker's in-flight task is redelivered
to the surviving worker, so a crawl started across 2 fetch-worker replicas
completes with every page reaching a terminal state even after one
replica is killed mid-crawl — **zero pages lost**.

Scope note on "zero duplicated versions" (the acceptance criteria's other
half): `page_versions` rows don't exist yet in Phase 2 — they're only
ever created by Task 4.3's version writer (see docs/DECISIONS.md's Task
2.10 entry). At-least-once redelivery *can* cause a killed task's page to
be fetched twice, which right now means an extra `process_page`/
`render_page` enqueue and an extra `fetched` counter increment — a real,
known, and documented limitation that Phase 4's raw_hash/clean_hash
idempotency (ARCHITECTURE.md §9.4: "every write is content-hash-keyed")
is what actually closes. This test asserts what Phase 2 can honestly
guarantee: no page is ever lost or left stuck.

Requires the Docker Compose stack running: postgres, redis, and
fetch-worker scaled to 2 (`docker compose up -d postgres redis && docker
compose up -d --scale fetch-worker=2 --no-recreate fetch-worker`). Skipped
automatically if the stack isn't reachable — see docs/RUNBOOK.md for the
manual reproduction steps used for the video.
"""

import http.server
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator

import docker
import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, Page
from ragcrawl.tasks.fetch import admit_seed_urls

pytestmark = pytest.mark.chaos

_PAGE_COUNT = 120
_COMPOSE_PROJECT = "distributed-rag-web-scraper"
_FETCH_WORKER_SERVICE = "fetch-worker"
_CRAWL_TIMEOUT_SECONDS = 180
_KILL_AFTER_FETCHED = 20  # kill one replica once the crawl is genuinely in flight


class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    """Serves _PAGE_COUNT trivial static pages, plus a permissive
    robots.txt (a 404 here would also mean "allow all" per robots.py, but
    being explicit avoids depending on that fallback for this test)."""

    def do_GET(self) -> None:
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
        elif self.path.startswith("/page/"):
            body = f"<html><body>fixture page {self.path}</body></html>".encode()
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _docker_client_or_skip() -> docker.DockerClient:
    try:
        client = docker.from_env()
        client.ping()
    except Exception as exc:
        pytest.skip(f"Docker is not reachable: {exc}")
    return client


def _running_fetch_worker_containers(client: docker.DockerClient) -> list:
    containers = client.containers.list(
        filters={
            "label": [
                f"com.docker.compose.project={_COMPOSE_PROJECT}",
                f"com.docker.compose.service={_FETCH_WORKER_SERVICE}",
            ]
        }
    )
    if len(containers) < 2:
        pytest.skip(
            f"Need >=2 running {_FETCH_WORKER_SERVICE} containers, found {len(containers)} — "
            "run `docker compose up -d --scale fetch-worker=2` first (see docs/RUNBOOK.md)."
        )
    return containers


@pytest.fixture
def fixture_server() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), _FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://host.docker.internal:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


def test_crawl_completes_with_zero_pages_lost_after_a_worker_is_sigkilled(
    engine: Engine, fixture_server: str
) -> None:
    client = _docker_client_or_skip()
    containers = _running_fetch_worker_containers(client)

    job_id = uuid.uuid4()
    seed_urls = [f"{fixture_server}/page/{i}" for i in range(_PAGE_COUNT)]
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="chaos: worker crash", seed_urls=seed_urls))
        session.commit()

    admit_seed_urls(str(job_id), seed_urls)  # synchronous: admits + enqueues fetch_page x N

    killed = False
    deadline = time.monotonic() + _CRAWL_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        with session_factory() as session:
            job = session.get(CrawlJob, job_id)
            fetched_or_failed = job.fetched + job.failed

        if not killed and fetched_or_failed >= _KILL_AFTER_FETCHED:
            victim = containers[0]
            victim.kill(signal="SIGKILL")
            killed = True

        if killed and fetched_or_failed >= _PAGE_COUNT:
            break
        time.sleep(1.0)

    assert killed, f"crawl never reached {_KILL_AFTER_FETCHED} fetched pages within the timeout"

    with session_factory() as session:
        job = session.get(CrawlJob, job_id)
        total_pages = session.execute(
            select(func.count()).select_from(Page).where(Page.job_id == job_id)
        ).scalar_one()
        stuck_pages = session.execute(
            select(func.count())
            .select_from(Page)
            .where(Page.job_id == job_id, Page.state.in_((PageState.DISCOVERED, PageState.QUEUED)))
        ).scalar_one()

    # Zero pages lost: every seed became exactly one Page row (admission's
    # dedupe guarantee), and every one of them reached a terminal state —
    # none stuck mid-flight because the worker that had it in hand died.
    assert total_pages == _PAGE_COUNT
    assert stuck_pages == 0
    assert job.fetched + job.failed >= _PAGE_COUNT


def _compose_restart_fetch_worker() -> None:
    """Manual-repro helper (not called by the test itself): brings the
    killed replica back so a subsequent run starts from a clean 2-replica
    baseline. docs/RUNBOOK.md's reproduction steps call this out
    explicitly instead of relying on this file.
    """
    subprocess.run(  # noqa: S603
        ["docker", "compose", "up", "-d", "--scale", f"{_FETCH_WORKER_SERVICE}=2"],
        check=True,
    )
