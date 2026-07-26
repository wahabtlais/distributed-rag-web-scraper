"""robots.txt fetching, parsing and caching (IMPLEMENTATION_PLAN.md Task 2.2).

Compliance gate (ARCHITECTURE.md §11.2, §19.1): fetched once per host,
parsed with stdlib's ``RobotFileParser`` (which already understands
Crawl-delay and Sitemap directives — no extension code needed), cached 24h
in Redis and durably in the ``domains`` row. Fails closed: a robots.txt that
cannot be fetched at all (a genuine error, not merely "missing") denies
everything rather than allowing it.
"""

from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import redis as redis_lib
import structlog
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.models import Domain
from ragcrawl.core.redis import build_redis

logger = structlog.get_logger(__name__)

_CACHE_TTL_SECONDS = 24 * 60 * 60
_FETCH_TIMEOUT_SECONDS = 10.0


@lru_cache
def _default_redis() -> redis_lib.Redis:
    return build_redis(get_settings())


@lru_cache
def _default_session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


def _get_redis() -> redis_lib.Redis:
    """Indirection point so tests can monkeypatch without touching real Redis."""
    return _default_redis()


def _get_session_factory() -> sessionmaker[Session]:
    """Indirection point so tests can monkeypatch without touching real Postgres."""
    return _default_session_factory()


def is_allowed(url: str, user_agent: str) -> bool:
    """Whether ``user_agent`` may fetch ``url`` per its host's robots.txt.

    Fails closed: if robots.txt cannot be fetched at all (a genuine
    network/HTTP error, not just "doesn't exist"), this returns ``False``.
    """
    parser = _get_parser(url)
    if parser is None:
        return False
    return parser.can_fetch(user_agent, url)


def crawl_delay(host: str) -> float | None:
    """The Crawl-delay directive on ``host``, for this crawler's user agent."""
    parser = _get_parser_any_scheme(host)
    if parser is None:
        return None
    delay = parser.crawl_delay(get_settings().user_agent)
    return float(delay) if delay is not None else None


def sitemaps(host: str) -> list[str]:
    """Sitemap URLs declared in ``host``'s robots.txt."""
    parser = _get_parser_any_scheme(host)
    if parser is None:
        return []
    return list(parser.site_maps() or [])


def _get_parser_any_scheme(host: str) -> RobotFileParser | None:
    """``crawl_delay``/``sitemaps`` only ever receive a bare host, with no
    way to know which scheme the site actually serves over — try ``https``
    first (the common case) and fall back to ``http`` rather than assuming
    one and failing (repeatedly: a fetch failure is deliberately never
    cached, see ``_get_parser``) for every plain-HTTP site. The cache
    lookup inside ``_get_parser`` is already keyed by host alone, so a
    successful fetch under either scheme serves both going forward.
    """
    parser = _get_parser(f"https://{host}/")
    if parser is not None:
        return parser
    return _get_parser(f"http://{host}/")


def _get_parser(url: str) -> RobotFileParser | None:
    parts = urlsplit(url)
    host = parts.netloc
    cache_key = f"robots:{host}"

    redis_client = _get_redis()
    cached = redis_client.get(cache_key)
    if cached is not None:
        cached_body = cached.decode("utf-8") if isinstance(cached, bytes) else str(cached)
        return _parse(cached_body)

    fetched_body = _fetch(host, parts.scheme)
    if fetched_body is None:
        return None  # fetch error -> fail closed; don't cache a failure

    redis_client.setex(cache_key, _CACHE_TTL_SECONDS, fetched_body)
    _persist(host, fetched_body)
    return _parse(fetched_body)


def _fetch(host: str, scheme: str) -> str | None:
    """Fetch the robots.txt body.

    Returns an empty string for "missing" (404 -> allow all) and ``None``
    for a genuine fetch error (fail closed) — the two are deliberately
    distinguishable to the caller.
    """
    robots_url = f"{scheme}://{host}/robots.txt"
    settings = get_settings()
    try:
        response = httpx.get(
            robots_url,
            timeout=_FETCH_TIMEOUT_SECONDS,
            headers={"User-Agent": settings.user_agent},
        )
    except httpx.HTTPError as exc:
        logger.warning("robots_fetch_failed", host=host, error=str(exc))
        return None

    if response.status_code == 404:
        return ""

    if response.is_success:
        return response.text

    logger.warning("robots_fetch_failed", host=host, status_code=response.status_code)
    return None


def _persist(host: str, body: str) -> None:
    # Crawl-delay is parsed here and stored on the domain row, not just kept
    # in the Redis-cached parser `crawl_delay()` reads from — ``GET/PATCH
    # /domains`` (Task 7.7) needs it durably on the row to enforce its own
    # DoD ("the API cannot be used to become less polite than robots.txt
    # requires"); a value that only ever existed inside a 24h Redis cache
    # entry wouldn't be there for that endpoint to check against.
    delay = _parse(body).crawl_delay(get_settings().user_agent)

    session_factory = _get_session_factory()
    with session_factory() as session:
        domain = session.get(Domain, host)
        if domain is None:
            domain = Domain(host=host)
            session.add(domain)
        domain.robots_txt = body
        domain.robots_fetched_at = datetime.now(UTC)
        domain.crawl_delay_seconds = float(delay) if delay is not None else None
        session.commit()


def _parse(body: str) -> RobotFileParser:
    parser = RobotFileParser()
    parser.parse(body.splitlines())
    return parser
