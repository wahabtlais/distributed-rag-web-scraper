"""Integration tests for ragcrawl.frontier.dedupe (IMPLEMENTATION_PLAN.md
Task 2.4). Requires a reachable Redis (see docs/RUNBOOK.md).
"""

import threading

import pytest

import ragcrawl.frontier.dedupe as dedupe

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean_up():
    yield
    dedupe.clear_job("test-job")
    dedupe.clear_job("test-job-concurrent")


def test_first_call_true_subsequent_calls_false() -> None:
    assert dedupe.mark_seen("test-job", "hash-a") is True
    assert dedupe.mark_seen("test-job", "hash-a") is False
    assert dedupe.mark_seen("test-job", "hash-a") is False


def test_different_hashes_are_independent() -> None:
    assert dedupe.mark_seen("test-job", "hash-b") is True
    assert dedupe.mark_seen("test-job", "hash-c") is True


def test_clear_job_resets_dedupe_state() -> None:
    dedupe.mark_seen("test-job", "hash-d")
    dedupe.clear_job("test-job")
    assert dedupe.mark_seen("test-job", "hash-d") is True


def test_fifty_concurrent_callers_exactly_one_winner() -> None:
    results: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        result = dedupe.mark_seen("test-job-concurrent", "same-hash")
        with lock:
            results.append(result)

    threads = [threading.Thread(target=worker) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(results) == 1
