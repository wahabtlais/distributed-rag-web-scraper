"""Error classification and per-class retry policy
(IMPLEMENTATION_PLAN.md Task 2.8, ARCHITECTURE.md §11.7/§16.1).
"""

import random
from dataclasses import dataclass

import httpx

from ragcrawl.core.exceptions import (
    BlockedError,
    ParseError,
    PermanentClientError,
    RagCrawlError,
    ServerTransientError,
    ThrottledError,
    TransientNetworkError,
)
from ragcrawl.fetcher.http import (
    FetchResult,
    RedirectDeniedByRobotsError,
    ResponseTooLargeError,
    UnsupportedContentTypeError,
)

_PERMANENT_STATUS_CODES = {404, 410, 401}
_SERVER_TRANSIENT_STATUS_CODES = {500, 502, 504}
_BLOCK_STATUS_CODES = {403}
_BLOCK_PAGE_MARKERS = (
    "captcha",
    "unusual traffic",
    "verify you are human",
    "access denied",
)
_BLOCK_PAGE_SCAN_BYTES = 8192


def classify(result_or_exception: FetchResult | Exception) -> type[RagCrawlError]:
    """Classify a fetch outcome into one of the error classes above.

    Accepts either a raised exception or a *successful* FetchResult whose
    status code indicates an HTTP-level failure — fetch() doesn't raise
    on 4xx/5xx, it returns them, so both shapes have to be handled here.
    """
    if isinstance(result_or_exception, RagCrawlError):
        return type(result_or_exception)  # already typed (e.g. from extract/) — pass through

    if isinstance(result_or_exception, httpx.TimeoutException | httpx.NetworkError):
        return TransientNetworkError

    if isinstance(
        result_or_exception,
        ResponseTooLargeError | UnsupportedContentTypeError | RedirectDeniedByRobotsError,
    ):
        # None of these three are in ARCHITECTURE.md's table by name — a
        # retry can't fix an oversized body, a wrong content-type, or a
        # robots-disallowed redirect target, so all three are permanent.
        return PermanentClientError

    if isinstance(result_or_exception, Exception):
        # Unrecognized exception type: fail safe toward a bounded, backed-
        # off retry rather than either crashing or silently giving up.
        return TransientNetworkError

    result = result_or_exception
    status = result.status_code

    if status in _PERMANENT_STATUS_CODES:
        return PermanentClientError
    if status in _BLOCK_STATUS_CODES:
        return BlockedError
    if status == 429:
        return ThrottledError
    if status == 503:
        return ThrottledError if "retry-after" in result.headers else ServerTransientError
    if status in _SERVER_TRANSIENT_STATUS_CODES:
        return ServerTransientError
    if status < 400 and _looks_like_block_page(result):
        return BlockedError

    return ServerTransientError  # unrecognized status: bounded retry, not silent drop


def _looks_like_block_page(result: FetchResult) -> bool:
    """A 200-status response can still be a soft block (CAPTCHA/interstitial
    page) rather than real content. Only scan the first 8KB — these
    markers, when present, show up early (title, main heading), and
    scanning a full 10MB body on every ordinary successful fetch would be
    wasteful."""
    snippet = result.body[:_BLOCK_PAGE_SCAN_BYTES].decode("utf-8", errors="ignore").lower()
    return any(marker in snippet for marker in _BLOCK_PAGE_MARKERS)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int
    base_delay: float
    honors_retry_after: bool


_RETRY_POLICIES: dict[type[RagCrawlError], RetryPolicy] = {
    TransientNetworkError: RetryPolicy(max_attempts=5, base_delay=1.0, honors_retry_after=False),
    ServerTransientError: RetryPolicy(max_attempts=5, base_delay=1.0, honors_retry_after=False),
    ThrottledError: RetryPolicy(max_attempts=8, base_delay=1.0, honors_retry_after=True),
    BlockedError: RetryPolicy(max_attempts=10, base_delay=1.0, honors_retry_after=False),
    PermanentClientError: RetryPolicy(max_attempts=0, base_delay=0.0, honors_retry_after=False),
    ParseError: RetryPolicy(max_attempts=1, base_delay=1.0, honors_retry_after=False),
}


def retry_policy(error_class: type[RagCrawlError]) -> RetryPolicy:
    """The retry policy for a given error class."""
    return _RETRY_POLICIES[error_class]


def compute_backoff(policy: RetryPolicy, attempt: int) -> float:
    """Exponential backoff, capped at 300s, with ±25% jitter."""
    # 2.0, not 2 — int ** int types as Any in mypy's stubs (it has to
    # account for a negative exponent producing a float at runtime), which
    # would otherwise infect this whole expression's type.
    capped = min(policy.base_delay * (2.0**attempt), 300.0)
    jitter_factor = 1 + random.uniform(-0.25, 0.25)
    return capped * jitter_factor
