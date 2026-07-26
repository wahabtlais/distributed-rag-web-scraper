"""URL dedupe set — exactly-once fetch per canonical URL per job
(IMPLEMENTATION_PLAN.md Task 2.4).

Race-free across workers via Redis SETNX: only the first caller for a
given (job_id, url_hash) pair gets True; every subsequent caller,
regardless of which worker process it's on, gets False.
"""

from functools import lru_cache

import redis as redis_lib

from ragcrawl.core.config import get_settings
from ragcrawl.core.redis import build_redis

_DEFAULT_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days — outlasts any single crawl job


@lru_cache
def _redis() -> redis_lib.Redis:
    return build_redis(get_settings())


def mark_seen(job_id: str, url_hash: str, *, ttl_seconds: int = _DEFAULT_TTL_SECONDS) -> bool:
    """Atomically mark ``(job_id, url_hash)`` as seen.

    Returns True only for the caller that wins the race — i.e. only once
    per (job_id, url_hash), no matter how many workers call this
    concurrently for the same URL.
    """
    key = f"seen:{job_id}:{url_hash}"
    return bool(_redis().set(key, "1", nx=True, ex=ttl_seconds))


def unmark(job_id: str, url_hash: str) -> None:
    """Removes a ``(job_id, url_hash)`` dedupe mark.

    Used when admission passed dedupe but was then denied for a
    *retryable* reason (breaker open / rate limited, IMPLEMENTATION_PLAN.md
    Task 2.6's admission pipeline) — without this, a later retry of the
    same URL would be incorrectly rejected as a duplicate of itself,
    silently and permanently losing the URL instead of ever fetching it
    (a real bug found via Task 10.4's live benchmark; see docs/DECISIONS.md).
    """
    _redis().delete(f"seen:{job_id}:{url_hash}")


def clear_job(job_id: str) -> None:
    """Remove every dedupe key for ``job_id`` — e.g. to re-run a crawl job."""
    redis_client = _redis()
    cursor = 0
    pattern = f"seen:{job_id}:*"
    while True:
        cursor, keys = redis_client.scan(cursor=cursor, match=pattern, count=500)
        if keys:
            redis_client.delete(*keys)
        if cursor == 0:
            break
