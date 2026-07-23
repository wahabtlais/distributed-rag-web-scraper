"""Redis client factory and Lua script registry (IMPLEMENTATION_PLAN.md Task 1.3).

Redis holds only ephemeral coordination state — broker, politeness tokens,
dedupe sets, caches, locks, breaker state (Rule 4). Atomic cross-worker
primitives (the token bucket in ``frontier/politeness.py``, the dedupe set
in ``frontier/dedupe.py``) are implemented as Lua scripts registered through
``LuaScriptRegistry`` so they execute as a single atomic operation on the
Redis server rather than racing across independent GET/SET calls
(ARCHITECTURE.md §9.5).
"""

from typing import Any

import redis
import redis.asyncio as redis_asyncio
from redis.commands.core import Script

from ragcrawl.core.config import Settings


def build_redis(settings: Settings) -> redis.Redis:
    """Build the sync Redis client used by Celery workers and the CLI."""
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)


def build_async_redis(settings: Settings) -> redis_asyncio.Redis:
    """Build the async Redis client used by the FastAPI process."""
    return redis_asyncio.Redis.from_url(settings.redis_url, decode_responses=True)


def ping(client: redis.Redis) -> bool:
    """Synchronous health check — used by workers and the CLI."""
    try:
        return bool(client.ping())
    except redis.RedisError:
        return False


async def aping(client: redis_asyncio.Redis) -> bool:
    """Async health check — used by the API's ``/ready`` endpoint."""
    try:
        return bool(await client.ping())
    except redis.RedisError:
        return False


class LuaScriptRegistry:
    """Registers Lua scripts once per process and executes them by cached SHA.

    ``redis-py``'s ``Script`` wrapper calls ``EVALSHA`` and transparently
    falls back to ``EVAL`` (reloading the script) on a ``NOSCRIPT`` error —
    e.g. after a Redis restart — so callers never need to manage SHAs
    themselves.
    """

    def __init__(self, client: redis.Redis) -> None:
        self._client = client
        self._scripts: dict[str, Script] = {}

    def register(self, name: str, script: str) -> None:
        """Load a script and cache it under ``name``. Safe to call more than once."""
        self._scripts[name] = self._client.register_script(script)

    def run(self, name: str, keys: list[str], args: list[Any]) -> Any:
        """Execute a previously registered script by name."""
        if name not in self._scripts:
            raise KeyError(f"Lua script {name!r} is not registered")
        return self._scripts[name](keys=keys, args=args)
