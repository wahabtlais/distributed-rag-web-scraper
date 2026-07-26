"""Tests for ragcrawl.versioning.scheduling (IMPLEMENTATION_PLAN.md Task 4.5)."""

import pytest

from ragcrawl.versioning.scheduling import (
    _MAX_INTERVAL_SECONDS,
    _MIN_INTERVAL_SECONDS,
    compute_next_recrawl,
)

pytestmark = pytest.mark.unit


def test_changed_page_shrinks_the_interval() -> None:
    schedule = compute_next_recrawl(changed=True, current_interval_seconds=10_000)

    assert schedule.crawl_interval_seconds == 5_000


def test_unchanged_page_grows_the_interval() -> None:
    schedule = compute_next_recrawl(changed=False, current_interval_seconds=10_000)

    assert schedule.crawl_interval_seconds == 15_000


def test_first_ever_crawl_uses_a_default_interval() -> None:
    schedule = compute_next_recrawl(changed=False, current_interval_seconds=None)

    assert schedule.crawl_interval_seconds > 0


def test_volatile_page_converges_to_the_floor_over_ten_crawls() -> None:
    interval = None
    for _ in range(10):
        schedule = compute_next_recrawl(changed=True, current_interval_seconds=interval)
        interval = schedule.crawl_interval_seconds

    assert interval == _MIN_INTERVAL_SECONDS


def test_static_page_converges_to_the_ceiling_over_ten_crawls() -> None:
    interval = None
    for _ in range(10):
        schedule = compute_next_recrawl(changed=False, current_interval_seconds=interval)
        interval = schedule.crawl_interval_seconds

    assert interval == _MAX_INTERVAL_SECONDS


def test_interval_is_clamped_to_the_floor() -> None:
    schedule = compute_next_recrawl(changed=True, current_interval_seconds=1000)

    assert schedule.crawl_interval_seconds == _MIN_INTERVAL_SECONDS


def test_interval_is_clamped_to_the_ceiling() -> None:
    schedule = compute_next_recrawl(changed=False, current_interval_seconds=_MAX_INTERVAL_SECONDS)

    assert schedule.crawl_interval_seconds == _MAX_INTERVAL_SECONDS


def test_next_crawl_at_is_now_plus_the_interval() -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 1, 1, tzinfo=UTC)
    schedule = compute_next_recrawl(changed=False, current_interval_seconds=10_000, now=now)

    assert schedule.next_crawl_at == now + timedelta(seconds=schedule.crawl_interval_seconds)
