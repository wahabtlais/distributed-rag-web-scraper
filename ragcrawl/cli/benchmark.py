"""Scaling benchmark harness (IMPLEMENTATION_PLAN.md Task 2.18,
ARCHITECTURE.md §17.1).

Turns "does this scale?" into a repeatable measurement: crawl a
fixed-size, multi-domain page set, record wall time / throughput / error
rate as JSON, and compare across worker counts. No real fixture site
exists yet (Task 9.1) — ``--synthetic-domains`` spins up N in-process HTTP
servers serving trivial pages so this is usable today; ``--domains``
overrides that with real base URLs once a fixture site exists.

Multiple domains matter here specifically because rate limiting is
per-domain (ARCHITECTURE.md §11.3): benchmarking against a single host
would hit that host's rate limit long before it hit worker-count
scaling, measuring the wrong bottleneck entirely (§17.1 risk #6).
"""

import argparse
import http.server
import json
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.models import CrawlJob
from ragcrawl.core.redis import build_redis
from ragcrawl.tasks.fetch import admit_seed_urls

_RESULTS_DIR = Path(__file__).resolve().parents[2] / "benchmarks" / "results"
_POLL_INTERVAL_SECONDS = 2.0
_DEFAULT_PAGES_PER_DOMAIN = 60
_DEFAULT_SYNTHETIC_DOMAINS = 3


@dataclass(frozen=True)
class BenchmarkResult:
    worker_count: int
    page_count: int
    domain_count: int
    duration_seconds: float
    pages_per_minute: float
    error_rate: float
    timestamp: str


class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
        else:
            body = f"<html><body>benchmark fixture {self.path}</body></html>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@contextmanager
def _synthetic_domains(count: int) -> Iterator[list[str]]:
    """Starts ``count`` independent HTTP servers (real distinct hosts as
    far as the rate limiter is concerned — it keys on ``host:port``), bound
    to ``0.0.0.0`` so containerized fetch-workers can reach them via
    ``host.docker.internal``."""
    servers = [
        http.server.ThreadingHTTPServer(("0.0.0.0", 0), _FixtureHandler) for _ in range(count)
    ]
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for thread in threads:
        thread.start()
    try:
        yield [f"http://host.docker.internal:{s.server_port}" for s in servers]
    finally:
        for server in servers:
            server.shutdown()
        for thread in threads:
            thread.join()


def _reset_domain_state(domains: list[str]) -> None:
    """Clears rate-limit/breaker state a *previous* benchmark run against
    these same domains would have left behind, so each run starts from
    the same clean baseline instead of comparing a warm run to a cold
    one."""
    redis_client = build_redis(get_settings())
    for domain in domains:
        host = domain.split("//", 1)[-1]
        for prefix in ("ratelimit", "concurrency", "breaker"):
            redis_client.delete(f"{prefix}:{host}")


def run_benchmark(
    *,
    worker_count: int,
    domains: list[str],
    pages_per_domain: int = _DEFAULT_PAGES_PER_DOMAIN,
    timeout_seconds: float = 600.0,
) -> BenchmarkResult:
    """Crawls ``pages_per_domain`` synthetic pages on each of ``domains``,
    measuring wall time from dispatch to completion.

    ``worker_count`` is recorded as given by the caller — this function
    measures one job's timing; scaling Compose itself is
    ``scripts/record-benchmark.sh``'s job, so a benchmark run can be
    re-measured against an already-scaled stack without re-scaling it.
    """
    _reset_domain_state(domains)
    settings = get_settings()
    session_factory = build_session_factory(build_engine(settings))

    seed_urls = [f"{domain}/page/{i}" for domain in domains for i in range(pages_per_domain)]
    job_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            CrawlJob(id=job_id, name=f"benchmark-{worker_count}-workers", seed_urls=seed_urls)
        )
        session.commit()

    start = time.monotonic()
    # .delay(), not a direct call: admission does real I/O (robots.txt
    # fetches against `domains`, which for synthetic runs are
    # `host.docker.internal` URLs) that must run inside a worker
    # container, matching how `POST /crawl` dispatches this same task
    # (ragcrawl/api/routers/crawl.py). A direct call previously ran
    # admission on this CLI's own host process instead, where
    # `host.docker.internal` doesn't resolve at all (Task 10.4 finding —
    # see docs/DECISIONS.md).
    admit_seed_urls.delay(str(job_id), seed_urls)

    deadline = start + timeout_seconds
    while time.monotonic() < deadline:
        with session_factory() as session:
            job = session.get(CrawlJob, job_id)
            assert job is not None  # just created above; the id is ours
            done = job.fetched + job.failed
        if done >= len(seed_urls):
            break
        time.sleep(_POLL_INTERVAL_SECONDS)
    duration = time.monotonic() - start

    with session_factory() as session:
        job = session.get(CrawlJob, job_id)
        assert job is not None

    total = job.fetched + job.failed
    error_rate = job.failed / total if total else 0.0
    pages_per_minute = (job.fetched / duration) * 60 if duration > 0 else 0.0

    return BenchmarkResult(
        worker_count=worker_count,
        page_count=len(seed_urls),
        domain_count=len(domains),
        duration_seconds=round(duration, 2),
        pages_per_minute=round(pages_per_minute, 2),
        error_rate=round(error_rate, 4),
        timestamp=datetime.now(UTC).isoformat(),
    )


def write_result(result: BenchmarkResult) -> Path:
    _RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = _RESULTS_DIR / f"{result.worker_count}-workers-{int(time.time())}.json"
    path.write_text(json.dumps(asdict(result), indent=2) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Scaling benchmark harness (Task 2.18).")
    parser.add_argument("--workers", type=int, required=True, help="fetch-worker replica count")
    parser.add_argument(
        "--domains", type=str, default=None, help="comma-separated base URLs (overrides synthetic)"
    )
    parser.add_argument("--synthetic-domains", type=int, default=_DEFAULT_SYNTHETIC_DOMAINS)
    parser.add_argument("--pages-per-domain", type=int, default=_DEFAULT_PAGES_PER_DOMAIN)
    parser.add_argument("--timeout-seconds", type=float, default=600.0)
    args = parser.parse_args(argv)

    if args.domains:
        domains = [d.strip() for d in args.domains.split(",") if d.strip()]
        result = run_benchmark(
            worker_count=args.workers,
            domains=domains,
            pages_per_domain=args.pages_per_domain,
            timeout_seconds=args.timeout_seconds,
        )
    else:
        with _synthetic_domains(args.synthetic_domains) as domains:
            result = run_benchmark(
                worker_count=args.workers,
                domains=domains,
                pages_per_domain=args.pages_per_domain,
                timeout_seconds=args.timeout_seconds,
            )

    path = write_result(result)
    print(json.dumps(asdict(result), indent=2))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
