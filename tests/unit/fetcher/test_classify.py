"""Tests for ragcrawl.fetcher.classify (IMPLEMENTATION_PLAN.md Task 2.8)."""

import httpx
import pytest

from ragcrawl.core.exceptions import (
    BlockedError,
    ParseError,
    PermanentClientError,
    ServerTransientError,
    ThrottledError,
    TransientNetworkError,
)
from ragcrawl.fetcher.classify import classify, compute_backoff, retry_policy
from ragcrawl.fetcher.http import (
    FetchResult,
    RedirectDeniedByRobotsError,
    ResponseTooLargeError,
    UnsupportedContentTypeError,
)

pytestmark = pytest.mark.unit


def _result(
    status_code: int, headers: dict[str, str] | None = None, body: bytes = b""
) -> FetchResult:
    return FetchResult(
        status_code=status_code,
        final_url="https://example.com/page",
        headers=httpx.Headers(headers or {}),
        body=body,
        etag=None,
        last_modified=None,
        elapsed_seconds=0.1,
    )


@pytest.mark.parametrize(
    "status_code,expected",
    [
        (404, PermanentClientError),
        (410, PermanentClientError),
        (401, PermanentClientError),
        (403, BlockedError),
        (429, ThrottledError),
        (500, ServerTransientError),
        (502, ServerTransientError),
        (504, ServerTransientError),
    ],
)
def test_status_codes_classify_correctly(status_code: int, expected: type) -> None:
    assert classify(_result(status_code)) is expected


def test_503_without_retry_after_is_server_transient() -> None:
    assert classify(_result(503)) is ServerTransientError


def test_503_with_retry_after_is_throttled() -> None:
    result = _result(503, headers={"retry-after": "30"})
    assert classify(result) is ThrottledError


def test_permanent_errors_get_zero_retries() -> None:
    assert retry_policy(PermanentClientError).max_attempts == 0


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("boom"), httpx.ReadTimeout("boom")])
def test_httpx_timeout_exceptions_are_transient_network(exc: Exception) -> None:
    assert classify(exc) is TransientNetworkError


@pytest.mark.parametrize(
    "exc",
    [
        ResponseTooLargeError(123),
        UnsupportedContentTypeError("application/zip"),
        RedirectDeniedByRobotsError("https://example.com/blocked"),
    ],
)
def test_http_module_safety_exceptions_are_permanent(exc: Exception) -> None:
    assert classify(exc) is PermanentClientError


def test_block_page_heuristic_on_200_status() -> None:
    body = b"<html><body>Please solve this CAPTCHA to continue</body></html>"
    assert classify(_result(200, body=body)) is BlockedError


def test_already_typed_domain_exception_passes_through() -> None:
    # Simulates a ParseError raised later in the pipeline (extract/) being
    # routed back through the same classify() call as everything else.
    assert classify(ParseError("could not extract content")) is ParseError


def test_throttled_error_carries_retry_after() -> None:
    error = ThrottledError("throttled", retry_after=42.0)
    assert error.retry_after == 42.0


def test_jitter_produces_varying_delays_across_100_samples() -> None:
    policy = retry_policy(TransientNetworkError)
    delays = {compute_backoff(policy, attempt=2) for _ in range(100)}

    # If jitter weren't applied, every sample would be identical, and
    # synchronized retries across many workers become a thundering herd
    # (this task's actual DoD).
    assert len(delays) > 1


def test_backoff_never_exceeds_the_300_second_cap() -> None:
    policy = retry_policy(ThrottledError)
    delays = [compute_backoff(policy, attempt=20) for _ in range(100)]

    assert all(delay <= 300.0 * 1.25 for delay in delays)
