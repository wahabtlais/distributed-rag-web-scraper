"""Unit tests for ragcrawl.tasks.fetch (IMPLEMENTATION_PLAN.md Task 2.10)."""

import inspect

import pytest
from celery.exceptions import Retry

import ragcrawl.tasks.fetch as fetch_module
from ragcrawl.tasks.fetch import fetch_page

pytestmark = pytest.mark.unit

_MAX_BODY_LINES = 15


def test_fetch_page_body_is_thin() -> None:
    """Rule 8: the task body delegates everything, staying under 15 lines
    of actual logic — measured the same way a human would read it: no
    blank lines, no comments, no docstring/signature."""
    source_lines = inspect.getsource(fetch_page).splitlines()
    # Drop the @app.task(...) decorator block and the def signature: only
    # what's below "-> None:" is the task's own body.
    body_start = next(i for i, line in enumerate(source_lines) if line.rstrip().endswith(":"))
    body_lines = [
        line
        for line in source_lines[body_start + 1 :]
        if line.strip() and not line.strip().startswith("#")
    ]

    assert len(body_lines) <= _MAX_BODY_LINES, (
        f"fetch_page body is {len(body_lines)} lines, expected <= {_MAX_BODY_LINES}"
    )


class _FakePage:
    domain_id = "example.com"
    id = "11111111-1111-1111-1111-111111111111"


def test_gated_fetch_defers_via_retry_without_sleeping(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rule 28: a rate-limited or breaker-open domain must defer via
    ``self.retry(countdown=...)``, never a real ``time.sleep``. Calling the
    bound task directly (bypassing the broker entirely) keeps this fast,
    deterministic, and free of any dangling scheduled work — a real
    ``apply_async`` dispatch with a long countdown was tried first and
    rejected: it leaves a genuine broker-level delayed message that
    outlives the test process and gets redelivered against a database a
    *later* test run has already torn down (see docs/DECISIONS.md).
    """
    monkeypatch.setattr(fetch_module, "_job_should_halt", lambda job_id: False)
    monkeypatch.setattr(fetch_module, "_load_page", lambda page_id: _FakePage())
    monkeypatch.setattr(fetch_module, "_check_gates", lambda host: 30.0)
    sleep_calls: list[float] = []
    monkeypatch.setattr("time.sleep", lambda seconds: sleep_calls.append(seconds))

    with pytest.raises(Retry):
        fetch_page(page_id="x", url="https://example.com/x", job_id="y")

    assert sleep_calls == []
