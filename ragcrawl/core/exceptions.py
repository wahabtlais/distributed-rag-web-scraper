"""Domain exception hierarchy — drives retry classification
(IMPLEMENTATION_PLAN.md Task 2.8, ARCHITECTURE.md §11.7).
"""


class RagCrawlError(Exception):
    """Base class for every domain exception in this package."""


class TransientNetworkError(RagCrawlError):
    """DNS failure, connection reset, timeout. Retry with backoff."""


class ServerTransientError(RagCrawlError):
    """5xx server error. Retry with backoff."""


class ThrottledError(RagCrawlError):
    """429, or 503 with a Retry-After header. Retry, honoring Retry-After."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class BlockedError(RagCrawlError):
    """403 streak, or a CAPTCHA/block-page heuristic match. Trips the breaker."""


class PermanentClientError(RagCrawlError):
    """404/410/401 — or any of our own failure modes that a retry can't fix
    (oversized body, wrong content-type, redirected somewhere robots
    disallows). Never retried."""


class ParseError(RagCrawlError):
    """Malformed content, or extraction returned nothing. One retry, then
    dead-letter."""
