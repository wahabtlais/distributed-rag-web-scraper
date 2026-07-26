"""Unified diffing and change-ratio computation (IMPLEMENTATION_PLAN.md
Task 4.4, ARCHITECTURE.md §12.4).
"""

import difflib

_MAX_DIFF_CHARS = 50_000
_TRUNCATION_MARKER = "\n... [diff truncated] ...\n"


def compute_diff(previous_text: str | None, current_text: str) -> str | None:
    """Unified diff from ``previous_text`` to ``current_text``, or
    ``None`` if there's no previous version to diff against (a page's
    first crawl)."""
    if previous_text is None:
        return None

    diff_lines = difflib.unified_diff(
        previous_text.splitlines(keepends=True),
        current_text.splitlines(keepends=True),
        fromfile="previous",
        tofile="current",
    )
    diff = "".join(diff_lines)
    if len(diff) > _MAX_DIFF_CHARS:
        diff = diff[:_MAX_DIFF_CHARS] + _TRUNCATION_MARKER
    return diff


def compute_change_ratio(previous_text: str | None, current_text: str) -> float:
    """A similarity-derived change ratio in ``[0, 1]``: 0 = identical, 1
    = wholly different."""
    if previous_text is None:
        return 1.0  # nothing to compare against — the whole page is "new"
    if previous_text == current_text:
        return 0.0
    similarity = difflib.SequenceMatcher(None, previous_text, current_text).ratio()
    return 1.0 - similarity
