"""Redis Lua token bucket for per-domain rate limiting, and a per-domain
concurrency semaphore (IMPLEMENTATION_PLAN.md Task 2.3).

The token bucket must be Lua (ARCHITECTURE.md §9.5, Rule 27): a Python
GET/SET pair to implement refill-and-consume races across concurrent
workers and silently exceeds the configured rate — an ethics failure, not
just a bug, since this is the only thing standing between "20 workers"
and "20x the load on someone else's site." Concurrency limiting doesn't
need Lua: a single INCR/DECR is already atomic on its own.
"""

from dataclasses import dataclass
from functools import lru_cache

import redis as redis_lib
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.models import Domain
from ragcrawl.core.redis import LuaScriptRegistry, build_redis
from ragcrawl.frontier.robots import crawl_delay

_TOKEN_BUCKET_SCRIPT_NAME = "token_bucket"

# KEYS[1]: bucket hash key. ARGV[1]: rate (tokens/sec). ARGV[2]: burst
# (bucket capacity). Refills by elapsed wall-clock time using Redis's own
# TIME command — never the caller's clock, so this stays correct even
# with clock drift between worker machines. Numbers needing decimal
# precision come back as strings: Lua-to-RESP conversion truncates floats
# to integers otherwise, which would silently break the wait_seconds math.
_TOKEN_BUCKET_SCRIPT = """
local bucket_key = KEYS[1]
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])

local time_result = redis.call('TIME')
local now = tonumber(time_result[1]) + (tonumber(time_result[2]) / 1000000)

local bucket = redis.call('HMGET', bucket_key, 'tokens', 'timestamp')
local tokens = tonumber(bucket[1])
local last_time = tonumber(bucket[2])

if tokens == nil then
    tokens = burst
    last_time = now
end

local elapsed = now - last_time
if elapsed > 0 then
    tokens = math.min(burst, tokens + (elapsed * rate))
end

local granted = 0
local wait_seconds = 0

if tokens >= 1 then
    tokens = tokens - 1
    granted = 1
else
    wait_seconds = (1 - tokens) / rate
end

redis.call('HMSET', bucket_key, 'tokens', tostring(tokens), 'timestamp', tostring(now))
redis.call('EXPIRE', bucket_key, math.ceil(burst / rate) + 60)

return {granted, tostring(wait_seconds)}
"""


#! Result type and lazy singletons
@dataclass(frozen=True)
class AcquireResult:
    granted: bool
    wait_seconds: float


@lru_cache
def _redis() -> redis_lib.Redis:
    return build_redis(get_settings())


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


@lru_cache
def _registry() -> LuaScriptRegistry:
    registry = LuaScriptRegistry(_redis())
    registry.register(_TOKEN_BUCKET_SCRIPT_NAME, _TOKEN_BUCKET_SCRIPT)
    return registry


#! Per-domain policy lookup (and the crawl_delay integration)
def _domain_policy(host: str) -> tuple[float, int, int]:
    """(rate, burst, max_concurrency) for ``host``, falling back to
    ``Settings`` defaults when the domain has no row yet.

    Note: the ``domains`` table has no per-domain "burst" column
    (ARCHITECTURE.md §8 only defines ``max_rps``/``max_concurrency``), so
    burst is always the global ``Settings`` default — only rate and
    concurrency are per-domain overridable today.
    """
    settings = get_settings()
    with _session_factory()() as session:
        domain = session.get(Domain, host)

    rate = domain.max_rps if domain is not None else settings.default_rate_limit_rps
    max_concurrency = domain.max_concurrency if domain is not None else 2
    burst = settings.default_rate_limit_burst

    delay = crawl_delay(host)
    if delay is not None and delay > 0:
        rate = min(rate, 1.0 / delay)  # Crawl-delay overrides only when stricter

    return rate, burst, max_concurrency


#! The public functions
def try_acquire(host: str) -> AcquireResult:
    """Attempt to consume one rate-limit token for ``host``.

    Atomic across every worker process, regardless of host (§9.5) — this
    is why the refill-and-consume logic lives in Lua, not a Python
    GET/SET pair.
    """
    rate, burst, _ = _domain_policy(host)
    granted, wait_seconds = _registry().run(
        _TOKEN_BUCKET_SCRIPT_NAME, keys=[f"ratelimit:{host}"], args=[rate, burst]
    )
    return AcquireResult(granted=bool(int(granted)), wait_seconds=float(wait_seconds))


def try_acquire_concurrency_slot(host: str) -> bool:
    """Reserve one of ``host``'s concurrent-request slots.

    Every grant here must be paired with a later ``release_concurrency_slot``
    call (in a ``finally`` block), or the slot leaks until its TTL expires.
    """
    _, _, max_concurrency = _domain_policy(host)
    key = f"concurrency:{host}"
    current = _redis().incr(key)
    _redis().expire(key, 300)  # safety net against a leaked slot from a crashed worker
    if current > max_concurrency:
        _redis().decr(key)
        return False
    return True


def release_concurrency_slot(host: str) -> None:
    """Release a slot acquired by ``try_acquire_concurrency_slot``."""
    key = f"concurrency:{host}"
    if _redis().decr(key) < 0:
        _redis().set(key, 0)  # guard against a double-release going negative
