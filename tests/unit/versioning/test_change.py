"""Tests for ragcrawl.versioning.change (IMPLEMENTATION_PLAN.md Task 4.2)."""

import pytest

from ragcrawl.versioning.change import ChangeDecision, ChangeTier, check_clean_hash, check_raw_hash

pytestmark = pytest.mark.unit


def test_raw_hash_tier_fires_when_hashes_match() -> None:
    decision, tier = check_raw_hash("abc123", current_raw_hash="abc123")

    assert decision == ChangeDecision.UNCHANGED
    assert tier == ChangeTier.RAW_HASH


def test_raw_hash_tier_reports_changed_when_no_current_version_exists() -> None:
    decision, tier = check_raw_hash("abc123", current_raw_hash=None)

    assert decision == ChangeDecision.CHANGED
    assert tier == ChangeTier.CHANGED


def test_clean_hash_tier_fires_when_hashes_match() -> None:
    decision, tier = check_clean_hash("def456", current_clean_hash="def456")

    assert decision == ChangeDecision.UNCHANGED
    assert tier == ChangeTier.CLEAN_HASH


def test_a_real_change_passes_all_tiers_as_changed() -> None:
    raw_decision, raw_tier = check_raw_hash("new-raw", current_raw_hash="old-raw")
    clean_decision, clean_tier = check_clean_hash("new-clean", current_clean_hash="old-clean")

    assert raw_decision == ChangeDecision.CHANGED
    assert raw_tier == ChangeTier.CHANGED
    assert clean_decision == ChangeDecision.CHANGED
    assert clean_tier == ChangeTier.CHANGED
