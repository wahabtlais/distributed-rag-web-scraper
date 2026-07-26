"""Per-API-key rate limiting (IMPLEMENTATION_PLAN.md Task 7.2,
ARCHITECTURE.md §14).

A fixed-window counter in Redis — ``INCR`` a per-key-per-window counter,
set to expire after the window. Atomic enough for API abuse prevention
without a token-bucket Lua script: unlike per-domain crawl politeness
(Task 2.5), this doesn't need sub-second burst precision, just a budget
per key per second.
"""

from dataclasses import dataclass

from redis.asyncio import Redis

_WINDOW_SECONDS = 1


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    retry_after_seconds: int


async def check_rate_limit(
    redis: Redis, api_key: str, *, tier: str, limit_rps: float
) -> RateLimitResult:
    key = f"ratelimit:{tier}:{api_key}"
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, _WINDOW_SECONDS)
    if count <= limit_rps:
        return RateLimitResult(allowed=True, retry_after_seconds=0)
    ttl = await redis.ttl(key)
    return RateLimitResult(allowed=False, retry_after_seconds=max(ttl, 1))
