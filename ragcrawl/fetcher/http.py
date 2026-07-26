"""HTTP fetcher — correct, bounded, conditional acquisition of bytes
(IMPLEMENTATION_PLAN.md Task 2.7).

One shared httpx.Client (HTTP/2, connection pooling, granular timeouts)
services every fetch. Oversized or wrong-content-type responses are
detected and aborted while still streaming — never buffered in full and
rejected after the fact.
"""

import time
from dataclasses import dataclass
from functools import lru_cache

import httpx

from ragcrawl.core.config import Settings, get_settings
from ragcrawl.frontier.canonical import canonicalize
from ragcrawl.frontier.robots import is_allowed

_ALLOWED_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "application/pdf", "text/plain")
_CHUNK_SIZE = 64 * 1024


class ResponseTooLargeError(Exception):
    """Raised when a response body exceeds ``Settings.fetch_max_body_bytes``."""


class UnsupportedContentTypeError(Exception):
    """Raised when a response's Content-Type isn't HTML/PDF/text."""


class RedirectDeniedByRobotsError(Exception):
    """Raised when a redirect chain lands on a URL robots.txt disallows."""


class TotalTimeoutError(Exception):
    """Raised when a response takes longer than ``Settings.fetch_total_timeout_s``
    in total, even if no single read exceeds the per-read timeout."""


@dataclass(frozen=True)
class FetchResult:
    status_code: int
    final_url: str
    headers: httpx.Headers
    body: bytes
    etag: str | None
    last_modified: str | None
    elapsed_seconds: float


def _full_user_agent(settings: Settings) -> str:
    return f"{settings.user_agent} (+{settings.contact_url})"


@lru_cache
def _client() -> httpx.Client:
    settings = get_settings()
    return httpx.Client(
        http2=True,
        follow_redirects=True,
        max_redirects=settings.fetch_max_redirects,
        timeout=httpx.Timeout(
            connect=settings.fetch_connect_timeout_s,
            read=settings.fetch_read_timeout_s,
            write=settings.fetch_read_timeout_s,
            pool=settings.fetch_connect_timeout_s,
        ),
    )


def fetch(url: str, *, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
    """Fetch ``url``, sending conditional-GET headers if validators are given.

    Failure *classification* (which of these should be retried, and how)
    is ``fetcher/classify.py``'s job, not this function's — ``fetch()``'s
    contract is just to detect each condition correctly. httpx raises its
    own exceptions for connect/read timeouts and connection errors; this
    module raises ``ResponseTooLargeError``, ``UnsupportedContentTypeError``,
    ``RedirectDeniedByRobotsError``, or ``TotalTimeoutError`` for the
    conditions it detects itself.
    """
    settings = get_settings()
    headers = {"User-Agent": _full_user_agent(settings)}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    start = time.monotonic()

    with _client().stream("GET", url, headers=headers) as response:
        final_url = str(response.url)
        if final_url != url:
            _reverify_redirect_target(final_url, settings)

        if response.status_code != 304:
            _check_content_type(response)

        body = _read_body_with_cap(response, settings, start)

    return FetchResult(
        status_code=response.status_code,
        final_url=final_url,
        headers=response.headers,
        body=body,
        etag=response.headers.get("etag"),
        last_modified=response.headers.get("last-modified"),
        elapsed_seconds=time.monotonic() - start,
    )


def _reverify_redirect_target(final_url: str, settings: Settings) -> None:
    canonical_final = canonicalize(final_url)
    if not is_allowed(canonical_final, settings.user_agent):
        raise RedirectDeniedByRobotsError(final_url)


def _check_content_type(response: httpx.Response) -> None:
    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in _ALLOWED_CONTENT_TYPES:
        raise UnsupportedContentTypeError(content_type)


def _read_body_with_cap(response: httpx.Response, settings: Settings, start: float) -> bytes:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes(_CHUNK_SIZE):
        total += len(chunk)
        if total > settings.fetch_max_body_bytes:
            raise ResponseTooLargeError(total)
        if time.monotonic() - start > settings.fetch_total_timeout_s:
            raise TotalTimeoutError(time.monotonic() - start)
        chunks.append(chunk)
    return b"".join(chunks)
