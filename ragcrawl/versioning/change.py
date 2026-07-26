"""Three-tier incremental change detection (IMPLEMENTATION_PLAN.md Task 4.2,
ARCHITECTURE.md §11.10).

Tier 1 (HTTP 304) is decided inline in ``ragcrawl.tasks.fetch`` itself —
the fetcher already knows before this module would ever be consulted.
This module covers tiers 2 and 3: raw_hash (checked right after a fetch,
before spending time on extraction) and clean_hash (checked after
extraction, catching a cosmetic-only change the raw bytes didn't rule out).
"""

from enum import StrEnum


class ChangeTier(StrEnum):
    HTTP_304 = "http_304"
    RAW_HASH = "raw_hash"
    CLEAN_HASH = "clean_hash"
    CHANGED = "changed"  # no tier matched — genuinely new/changed content


class ChangeDecision(StrEnum):
    UNCHANGED = "unchanged"
    CHANGED = "changed"


def check_raw_hash(
    new_raw_hash: str, current_raw_hash: str | None
) -> tuple[ChangeDecision, ChangeTier]:
    """Tier 2. ``current_raw_hash`` is ``None`` on a page's first-ever crawl."""
    if current_raw_hash is not None and new_raw_hash == current_raw_hash:
        return ChangeDecision.UNCHANGED, ChangeTier.RAW_HASH
    return ChangeDecision.CHANGED, ChangeTier.CHANGED


def check_clean_hash(
    new_clean_hash: str, current_clean_hash: str | None
) -> tuple[ChangeDecision, ChangeTier]:
    """Tier 3."""
    if current_clean_hash is not None and new_clean_hash == current_clean_hash:
        return ChangeDecision.UNCHANGED, ChangeTier.CLEAN_HASH
    return ChangeDecision.CHANGED, ChangeTier.CHANGED
