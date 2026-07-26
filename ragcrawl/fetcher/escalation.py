"""Render-escalation heuristic — decide, per fetched page, whether the raw
HTML is good enough or a render pass is worth the extra cost
(IMPLEMENTATION_PLAN.md Task 2.12, ARCHITECTURE.md §11.5).
"""

import re
from functools import lru_cache
from urllib.parse import urlsplit

import redis as redis_lib

from ragcrawl.core.config import get_settings
from ragcrawl.core.enums import RenderPolicy
from ragcrawl.core.redis import build_redis
from ragcrawl.fetcher.recipes import Recipe

_SCRIPT_TAG_RE = re.compile(rb"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_SPA_ROOT_RE = re.compile(r'id=["\'](root|app|__next)["\'][^>]*>(\s*)<', re.IGNORECASE)
_MIN_TEXT_CHARS = 500
_MIN_SCRIPT_BYTE_RATIO = 0.5
_CACHE_TTL_SECONDS = 24 * 60 * 60
_CACHE_KEY_PREFIX = "escalation:"


@lru_cache
def _redis() -> redis_lib.Redis:
    return build_redis(get_settings())


def should_render(
    url: str,
    body: bytes,
    recipe: Recipe | None,
    override_render_policy: RenderPolicy = RenderPolicy.AUTO,
) -> bool:
    """Whether ``url``'s already-fetched ``body`` warrants a render pass.

    Config always wins, most specific first: an explicit non-``auto``
    ``render_policy`` on the matched recipe short-circuits the heuristic
    entirely; failing that, ``override_render_policy`` — the caller's
    resolved precedence between ``domains.render_policy`` and
    ``crawl_jobs.render_policy`` (see ``ragcrawl.tasks.fetch._resolve_render_policy_override``,
    domain wins over job since it's the more durable, operator-set
    control) — does the same. Otherwise, the decision is cached in Redis —
    keyed by the recipe's URL pattern, or by host when no recipe matched —
    so a whole site section pays the "first fetch was wasted, should have
    rendered" cost exactly once, not on every page.
    """
    if recipe is not None and recipe.render_policy is not RenderPolicy.AUTO:
        return recipe.render_policy is RenderPolicy.ALWAYS
    if override_render_policy is not RenderPolicy.AUTO:
        return override_render_policy is RenderPolicy.ALWAYS

    cache_key = _cache_key(url, recipe)
    cached = _redis().get(cache_key)
    if cached is not None:
        return cached == "1"

    decision = _looks_like_an_unrendered_shell(body)
    _redis().set(cache_key, "1" if decision else "0", ex=_CACHE_TTL_SECONDS)
    return decision


def _looks_like_an_unrendered_shell(body: bytes) -> bool:
    text = body.decode("utf-8", errors="ignore")
    # A crude tag-stripping proxy for "extracted text" — real boilerplate
    # removal is Phase 3's trafilatura pipeline (extract/boilerplate.py),
    # which doesn't exist yet. Good enough for a coarse shell/no-shell
    # signal; Phase 3 doesn't need to revisit this decision retroactively.
    visible_text = _TAG_RE.sub(" ", text)
    script_bytes = sum(len(m.group(0)) for m in _SCRIPT_TAG_RE.finditer(body))
    script_ratio = script_bytes / len(body) if body else 0.0

    if len(visible_text.strip()) < _MIN_TEXT_CHARS and script_ratio > _MIN_SCRIPT_BYTE_RATIO:
        return True

    return _has_empty_spa_root(text)


def _has_empty_spa_root(text: str) -> bool:
    match = _SPA_ROOT_RE.search(text)
    return match is not None and not match.group(2).strip()


def _cache_key(url: str, recipe: Recipe | None) -> str:
    # Falls back to host (not the full URL) when no recipe matched, so
    # unconfigured pages under the same site still share one decision
    # instead of each re-deciding independently.
    pattern = recipe.pattern if recipe is not None else urlsplit(url).netloc
    return f"{_CACHE_KEY_PREFIX}{pattern}"
