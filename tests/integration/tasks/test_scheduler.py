"""Integration tests for ragcrawl.tasks.beat (IMPLEMENTATION_PLAN.md Task 2.16).

Tests the Redis leader-election primitives directly (real Redis), rather
than spinning up real ``celery beat`` OS processes — the correctness
property under test ("two instances -> exactly one leader", "leader death
-> standby acquires within the TTL") is fully exercised at this level,
and doing it this way keeps the test fast and deterministic.
"""

import time
import uuid
from collections.abc import Iterator

import pytest

from ragcrawl.tasks.beat import _LEADER_KEY, _redis, current_leader, try_acquire_or_renew_leadership

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean_leader_key() -> Iterator[None]:
    _redis().delete(_LEADER_KEY)
    yield
    _redis().delete(_LEADER_KEY)


def test_first_instance_becomes_leader() -> None:
    instance_a = uuid.uuid4().hex

    assert try_acquire_or_renew_leadership(instance_a, ttl_seconds=5) is True
    assert current_leader() == instance_a


def test_second_instance_cannot_acquire_while_first_holds_the_lock() -> None:
    instance_a = uuid.uuid4().hex
    instance_b = uuid.uuid4().hex
    assert try_acquire_or_renew_leadership(instance_a, ttl_seconds=5) is True

    acquired_b = try_acquire_or_renew_leadership(instance_b, ttl_seconds=5)

    assert acquired_b is False
    assert current_leader() == instance_a  # exactly one leader


def test_leader_can_renew_its_own_lease_past_the_original_ttl() -> None:
    instance_a = uuid.uuid4().hex
    assert try_acquire_or_renew_leadership(instance_a, ttl_seconds=1) is True

    time.sleep(0.5)
    assert try_acquire_or_renew_leadership(instance_a, ttl_seconds=1) is True  # renews

    time.sleep(0.7)  # t=1.2 total -- past the original 1s TTL, but renewed at t=0.5
    assert current_leader() == instance_a


def test_standby_acquires_after_leader_stops_renewing_within_the_ttl() -> None:
    instance_a = uuid.uuid4().hex
    instance_b = uuid.uuid4().hex
    assert try_acquire_or_renew_leadership(instance_a, ttl_seconds=1) is True

    # instance_a "dies": simply stops calling try_acquire_or_renew_leadership.
    deadline = time.monotonic() + 3.0
    acquired = False
    while time.monotonic() < deadline:
        if try_acquire_or_renew_leadership(instance_b, ttl_seconds=1):
            acquired = True
            break
        time.sleep(0.1)

    assert acquired is True
    assert current_leader() == instance_b
