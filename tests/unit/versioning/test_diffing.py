"""Tests for ragcrawl.versioning.diffing (IMPLEMENTATION_PLAN.md Task 4.4)."""

import pytest

from ragcrawl.versioning.diffing import compute_change_ratio, compute_diff

pytestmark = pytest.mark.unit


def test_first_version_has_no_diff() -> None:
    assert compute_diff(None, "some content") is None


def test_known_diff_output() -> None:
    diff = compute_diff("line one\nline two\n", "line one\nline three\n")

    assert "-line two" in diff
    assert "+line three" in diff
    assert " line one" in diff  # unchanged context, unmarked (leading space, not +/-)


def test_truncates_huge_diffs_with_a_marker() -> None:
    previous = "a\n" * 100_000
    current = "b\n" * 100_000

    diff = compute_diff(previous, current)

    assert len(diff) < 60_000
    assert "[diff truncated]" in diff


def test_change_ratio_is_zero_for_identical_text() -> None:
    assert compute_change_ratio("identical text", "identical text") == 0.0


def test_change_ratio_is_high_for_wholly_different_text() -> None:
    ratio = compute_change_ratio("aaaaaaaaaa", "zzzzzzzzzz")

    assert ratio > 0.9


def test_change_ratio_is_one_for_a_brand_new_page() -> None:
    assert compute_change_ratio(None, "anything") == 1.0


def test_change_ratio_is_partial_for_a_small_edit() -> None:
    ratio = compute_change_ratio("The quick brown fox jumps.", "The quick brown dog jumps.")

    assert 0.0 < ratio < 0.5
