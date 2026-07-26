"""Per-domain circuit breaker — the correct response to an IP block is to
back off, not disguise the crawler (IMPLEMENTATION_PLAN.md Task 2.5,
ARCHITECTURE.md §11.8).

Three states per domain, in Redis: closed (normal) -> open (blocked, all
requests denied) after 5 consecutive hard failures -> half-open (exactly
one probe allowed) once the cooldown elapses -> closed again on success,
or open again with a doubled cooldown on failure.
"""

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

import redis as redis_lib
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import BreakerState
from ragcrawl.core.models import Domain
from ragcrawl.core.redis import LuaScriptRegistry, build_redis

_FAILURE_THRESHOLD = 5
_INITIAL_COOLDOWN_SECONDS = 15 * 60
_PROBE_SCRIPT_NAME = "breaker_try_probe"

# KEYS[1]: breaker hash key. ARGV[1]: current unix time.
#
# Decides, in one atomic round trip, whether this specific caller may
# proceed: 'closed' (no restriction), 'granted' (this call IS the single
# allowed probe — and the same call is what flips the stored state to
# half_open, so every other concurrent caller immediately sees half_open
# and gets 'denied'), or 'denied'. This has to be Lua for the same reason
# Task 2.3's token bucket does: a Python read-state-then-write-state pair
# would let two workers both see "cooldown expired" and both probe at
# once, defeating the entire point of "exactly one."
_PROBE_SCRIPT = """
local state = redis.call('HGET', KEYS[1], 'state')
if state == false or state == 'closed' then
    return 'closed'
end

if state == 'half_open' then
    return 'denied'
end

local opened_at = tonumber(redis.call('HGET', KEYS[1], 'opened_at'))
local cooldown = tonumber(redis.call('HGET', KEYS[1], 'cooldown_seconds'))
local now = tonumber(ARGV[1])

if now < opened_at + cooldown then
    return 'denied'
end

redis.call('HSET', KEYS[1], 'state', 'half_open')
return 'granted'
"""


@dataclass(frozen=True)
class BreakerCheckResult:
    allowed: bool
    state: BreakerState
    retry_after: float | None = None


@lru_cache
def _redis() -> redis_lib.Redis:
    return build_redis(get_settings())


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


@lru_cache
def _registry() -> LuaScriptRegistry:
    registry = LuaScriptRegistry(_redis())
    registry.register(_PROBE_SCRIPT_NAME, _PROBE_SCRIPT)
    return registry


def _key(host: str) -> str:
    return f"breaker:{host}"


def check(host: str) -> BreakerCheckResult:
    """Whether a request to ``host`` may proceed right now.

    Call this before every fetch (after robots/politeness admission).
    """
    result = _registry().run(_PROBE_SCRIPT_NAME, keys=[_key(host)], args=[time.time()])

    if result == "closed":
        return BreakerCheckResult(allowed=True, state=BreakerState.CLOSED)

    if result == "granted":
        _mirror_to_domain(host, BreakerState.HALF_OPEN)
        return BreakerCheckResult(allowed=True, state=BreakerState.HALF_OPEN)

    data = _redis().hgetall(_key(host))
    opened_at = float(data.get("opened_at", 0))
    cooldown = float(data.get("cooldown_seconds", _INITIAL_COOLDOWN_SECONDS))
    retry_after = max(0.0, opened_at + cooldown - time.time())
    state = BreakerState(str(data.get("state", BreakerState.OPEN.value)))
    return BreakerCheckResult(allowed=False, state=state, retry_after=retry_after)


def record_failure(host: str) -> None:
    """Record a hard failure (403/429/timeout — ARCHITECTURE.md §11.7's
    failure classification) for ``host``. A merely-retryable transient
    error should not call this — only failures suggesting an active block.
    """
    redis_client = _redis()
    key = _key(host)
    data = redis_client.hgetall(key)
    current_state = data.get("state", BreakerState.CLOSED.value)

    if current_state == BreakerState.HALF_OPEN.value:
        # The one probe failed: reopen with a doubled cooldown, so a
        # domain that's still blocking us gets progressively longer
        # breaks instead of being re-tested every 15 minutes forever.
        previous_cooldown = float(data.get("cooldown_seconds", _INITIAL_COOLDOWN_SECONDS))
        _trip(host, cooldown_seconds=previous_cooldown * 2)
        return

    consecutive_failures = int(data.get("consecutive_failures", 0)) + 1
    if consecutive_failures >= _FAILURE_THRESHOLD:
        _trip(host, cooldown_seconds=_INITIAL_COOLDOWN_SECONDS)
    else:
        redis_client.hset(key, "consecutive_failures", consecutive_failures)


def record_success(host: str) -> None:
    """Record a successful fetch for ``host``.

    Resets the failure streak. If the breaker was half-open, this success
    *is* the probe succeeding — it closes the breaker.
    """
    key = _key(host)
    _redis().hset(key, mapping={"state": BreakerState.CLOSED.value, "consecutive_failures": 0})
    _mirror_to_domain(host, BreakerState.CLOSED)


def _trip(host: str, *, cooldown_seconds: float) -> None:
    _redis().hset(
        _key(host),
        mapping={
            "state": BreakerState.OPEN.value,
            "consecutive_failures": _FAILURE_THRESHOLD,
            "opened_at": time.time(),
            "cooldown_seconds": cooldown_seconds,
        },
    )
    _mirror_to_domain(host, BreakerState.OPEN)


def _mirror_to_domain(host: str, state: BreakerState) -> None:
    """Mirror breaker state to the durable ``domains`` row, for the API
    and UI (ARCHITECTURE.md §14) — Redis is the fast path, Postgres is
    what everything outside the crawl workers actually reads.
    """
    with _session_factory()() as session:
        domain = session.get(Domain, host)
        if domain is None:
            domain = Domain(host=host)
            session.add(domain)
        domain.breaker_state = state
        if state == BreakerState.OPEN:
            domain.breaker_opened_at = datetime.now(UTC)
        session.commit()
