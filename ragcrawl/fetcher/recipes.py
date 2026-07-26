"""Declarative render recipes — per-site rendering strategy driven entirely
by config, never code (IMPLEMENTATION_PLAN.md Task 2.12, ARCHITECTURE.md
§11.5: "Adding a site must be a config change, not a code change.").
"""

import fnmatch
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ragcrawl.core.enums import RenderPolicy

_DEFAULT_RECIPES_PATH = Path(__file__).resolve().parents[2] / "config" / "sites.yaml"


@dataclass(frozen=True)
class InfiniteScrollParams:
    scroll_pause_seconds: float = 0.5
    max_scrolls: int = 20
    # Consecutive no-growth scrolls before giving up — the other half of
    # "stops at max scrolls, or when height is unchanged N times running".
    stability_checks: int = 2


@dataclass(frozen=True)
class ClickMoreParams:
    selector: str
    max_clicks: int = 10


@dataclass(frozen=True)
class Recipe:
    pattern: str
    render_policy: RenderPolicy = RenderPolicy.AUTO
    strategy: str = "none"
    wait_selector: str | None = None
    infinite_scroll: InfiniteScrollParams | None = None
    click_more: ClickMoreParams | None = None


def _parse_recipe(raw: dict[str, Any]) -> Recipe:
    infinite_scroll = (
        InfiniteScrollParams(**raw["infinite_scroll"]) if "infinite_scroll" in raw else None
    )
    click_more = ClickMoreParams(**raw["click_more"]) if "click_more" in raw else None
    return Recipe(
        pattern=raw["pattern"],
        render_policy=RenderPolicy(raw.get("render_policy", RenderPolicy.AUTO.value)),
        strategy=raw.get("strategy", "none"),
        wait_selector=raw.get("wait_selector"),
        infinite_scroll=infinite_scroll,
        click_more=click_more,
    )


@lru_cache
def load_recipes(path: Path = _DEFAULT_RECIPES_PATH) -> tuple[Recipe, ...]:
    """Load and parse ``config/sites.yaml``.

    Cached per path — the file is read once per process, matching every
    other lazy singleton in this codebase. A missing file is not an
    error: it just means no site has a recipe yet.
    """
    if not path.exists():
        return ()
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return tuple(_parse_recipe(entry) for entry in data.get("sites", []))


def match_recipe(url: str, recipes: tuple[Recipe, ...] | None = None) -> Recipe | None:
    """The first recipe whose glob ``pattern`` matches ``url``, or ``None``
    if no site-specific recipe applies (the common case — most sites need
    no special handling at all).
    """
    candidates = recipes if recipes is not None else load_recipes()
    for recipe in candidates:
        if fnmatch.fnmatch(url, recipe.pattern):
            return recipe
    return None
