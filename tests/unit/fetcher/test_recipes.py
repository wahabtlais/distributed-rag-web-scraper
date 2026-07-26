"""Tests for ragcrawl.fetcher.recipes (IMPLEMENTATION_PLAN.md Task 2.12)."""

from pathlib import Path

import pytest

from ragcrawl.core.enums import RenderPolicy
from ragcrawl.fetcher.recipes import load_recipes, match_recipe

pytestmark = pytest.mark.unit


def test_config_sites_yaml_loads_and_has_at_least_three_entries() -> None:
    load_recipes.cache_clear()
    recipes = load_recipes()

    assert len(recipes) >= 3
    assert all(recipe.pattern for recipe in recipes)


def test_first_matching_pattern_wins() -> None:
    load_recipes.cache_clear()
    recipes = load_recipes()

    match = match_recipe("https://app.example.com/dashboard", recipes)

    assert match is not None
    assert match.render_policy is RenderPolicy.ALWAYS


def test_unmatched_url_returns_none() -> None:
    load_recipes.cache_clear()
    recipes = load_recipes()

    assert match_recipe("https://totally-unconfigured.test/page", recipes) is None


def test_missing_file_yields_no_recipes(tmp_path: Path) -> None:
    load_recipes.cache_clear()

    assert load_recipes(tmp_path / "does-not-exist.yaml") == ()


def test_adding_a_fourth_site_requires_zero_python_changes(tmp_path: Path) -> None:
    """DoD: a new site is a config edit — proven by loading a YAML file
    this test writes itself, with no change to ragcrawl.fetcher.recipes."""
    config_path = tmp_path / "sites.yaml"
    config_path.write_text(
        """
sites:
  - pattern: "https://newsite.example.com/*"
    render_policy: always
    strategy: infinite_scroll
    infinite_scroll:
      max_scrolls: 5
      stability_checks: 1
""",
        encoding="utf-8",
    )
    load_recipes.cache_clear()

    recipes = load_recipes(config_path)
    match = match_recipe("https://newsite.example.com/feed", recipes)

    assert match is not None
    assert match.strategy == "infinite_scroll"
    assert match.infinite_scroll is not None
    assert match.infinite_scroll.max_scrolls == 5
