"""Integration tests for ragcrawl.frontier.politeness (IMPLEMENTATION_PLAN.md
Task 2.3). Requires a reachable Postgres and Redis (see docs/RUNBOOK.md).
"""

import threading
import time

import pytest
from sqlalchemy.engine import Engine

import ragcrawl.frontier.politeness as politeness

pytestmark = pytest.mark.integration

_TEST_HOSTS = ["test-burst.example", "test-refill.example", "test-concurrency.example"]


@pytest.fixture(autouse=True)
def _prime_robots_cache_and_clean_up(engine: Engine):
    # `engine` isn't used directly here, but requesting it pulls in
    # conftest.py's bootstrap_schema() call against the same real Postgres
    # `try_acquire` -> `_domain_policy` queries — without it, `domains`
    # doesn't exist and every DB-touching call in this file fails.
    del engine

    # Pre-warm the shared robots.txt cache (same Redis key format robots.py
    # uses) for these fake hostnames, so try_acquire's crawl_delay lookup
    # never triggers a real, potentially slow/flaky DNS lookup for a domain
    # that doesn't actually exist.
    redis_client = politeness._redis()
    for host in _TEST_HOSTS:
        redis_client.setex(f"robots:{host}", 3600, "User-agent: *\nAllow: /\n")

    yield

    for host in _TEST_HOSTS:
        redis_client.delete(f"ratelimit:{host}", f"concurrency:{host}", f"robots:{host}")


def test_burst_then_denial() -> None:
    host = "test-burst.example"
    first = politeness.try_acquire(host)
    second = politeness.try_acquire(host)
    third = politeness.try_acquire(host)

    assert first.granted is True
    assert second.granted is True  # default burst is 2
    assert third.granted is False
    assert third.wait_seconds > 0


def test_refill_over_time() -> None:
    host = "test-refill.example"
    politeness.try_acquire(host)
    politeness.try_acquire(host)  # exhaust the default burst of 2
    assert politeness.try_acquire(host).granted is False

    time.sleep(1.1)  # default rate is 1/s, so at least one token refills

    assert politeness.try_acquire(host).granted is True


def test_concurrent_callers_never_exceed_rate_plus_burst() -> None:
    host = "test-concurrency.example"
    grants: list[bool] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            result = politeness.try_acquire(host)
        except BaseException as exc:  # noqa: BLE001 - surfaced via `errors`, not swallowed
            with lock:
                errors.append(exc)
            return
        with lock:
            grants.append(result.granted)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    start = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.monotonic() - start

    # A prior version of this test let a worker exception (e.g. a DB error)
    # silently produce zero grants — which then trivially satisfied the
    # "never exceeds" assertion below without proving anything. Asserting
    # every thread actually completed closes that hole.
    assert not errors, f"{len(errors)} worker(s) raised: {errors[0]!r}"
    assert len(grants) == 20

    granted_count = sum(grants)
    # rate=1/s, burst=2 by default. +1 is timing slack for however long
    # the 20 threads actually took to run against real Redis.
    max_expected = int(1.0 * elapsed) + 2 + 1
    assert granted_count <= max_expected
