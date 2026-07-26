"""Tests for ragcrawl.fetcher.escalation (IMPLEMENTATION_PLAN.md Task 2.12).

Uses a hand-written in-memory fake for Redis, monkeypatched in via
escalation._redis — same pattern as tests/unit/frontier/test_breaker.py —
so this stays a genuine ``unit`` test despite the module's real I/O.
"""

import pytest

import ragcrawl.fetcher.escalation as escalation
from ragcrawl.core.enums import RenderPolicy
from ragcrawl.fetcher.recipes import Recipe

pytestmark = pytest.mark.unit

URL = "https://example.com/page"

_SPA_SHELL_BODY = (
    b"<html><body><div id='root'></div><script>" + b"x" * 600 + b"</script></body></html>"
)
_ORDINARY_BODY = (
    b"<html><body><p>" + b"a real sentence full of content. " * 40 + b"</p></body></html>"
)
_EMPTY_ROOT_BODY = b"<html><body><div id='app'>   </div><p>short</p></body></html>"


class _FakeRedis:
    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self._store.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self._store[key] = value


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    redis_double = _FakeRedis()
    monkeypatch.setattr(escalation, "_redis", lambda: redis_double)
    return redis_double


def test_script_heavy_thin_page_escalates(fake_redis: _FakeRedis) -> None:
    assert escalation.should_render(URL, _SPA_SHELL_BODY, recipe=None) is True


def test_ordinary_content_page_does_not_escalate(fake_redis: _FakeRedis) -> None:
    assert escalation.should_render(URL, _ORDINARY_BODY, recipe=None) is False


def test_empty_spa_root_escalates_even_with_low_script_ratio(fake_redis: _FakeRedis) -> None:
    assert escalation.should_render(URL, _EMPTY_ROOT_BODY, recipe=None) is True


def test_recipe_render_policy_never_overrides_the_heuristic(fake_redis: _FakeRedis) -> None:
    recipe = Recipe(pattern="https://example.com/*", render_policy=RenderPolicy.NEVER)

    assert escalation.should_render(URL, _SPA_SHELL_BODY, recipe=recipe) is False


def test_recipe_render_policy_always_overrides_the_heuristic(fake_redis: _FakeRedis) -> None:
    recipe = Recipe(pattern="https://example.com/*", render_policy=RenderPolicy.ALWAYS)

    assert escalation.should_render(URL, _ORDINARY_BODY, recipe=recipe) is True


def test_auto_render_policy_defers_to_the_heuristic(fake_redis: _FakeRedis) -> None:
    # Two distinct recipe patterns — each decision is cached per pattern,
    # so reusing one pattern for both bodies would just replay the first
    # call's cached answer instead of exercising the heuristic twice.
    shell_recipe = Recipe(pattern="https://shell.example.com/*", render_policy=RenderPolicy.AUTO)
    ordinary_recipe = Recipe(
        pattern="https://ordinary.example.com/*", render_policy=RenderPolicy.AUTO
    )

    assert escalation.should_render(URL, _SPA_SHELL_BODY, recipe=shell_recipe) is True
    assert escalation.should_render(URL, _ORDINARY_BODY, recipe=ordinary_recipe) is False


def test_decision_is_cached_after_the_first_call(fake_redis: _FakeRedis) -> None:
    first = escalation.should_render(URL, _SPA_SHELL_BODY, recipe=None)
    # A body that would ordinarily decide the opposite way — proves the
    # second call is answered from the cache, not recomputed.
    second = escalation.should_render(URL, _ORDINARY_BODY, recipe=None)

    assert first is True
    assert second is True


def test_cache_key_is_scoped_per_recipe_pattern_not_per_url(fake_redis: _FakeRedis) -> None:
    recipe = Recipe(pattern="https://example.com/*", render_policy=RenderPolicy.AUTO)
    escalation.should_render("https://example.com/a", _SPA_SHELL_BODY, recipe=recipe)

    cached_for_a_different_url_same_pattern = escalation.should_render(
        "https://example.com/b", _ORDINARY_BODY, recipe=recipe
    )

    assert cached_for_a_different_url_same_pattern is True
