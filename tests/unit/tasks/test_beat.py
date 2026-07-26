"""Unit tests for ragcrawl.tasks.beat's tick-gating logic
(IMPLEMENTATION_PLAN.md Task 2.16).

Real Redis leader-election behavior is covered by
tests/integration/tasks/test_scheduler.py; these tests only verify
LeaderElectionScheduler.tick()'s own branching, with the leadership check
itself mocked out.
"""

import pytest
from celery.beat import PersistentScheduler

import ragcrawl.tasks.beat as beat_module

pytestmark = pytest.mark.unit


def _new_scheduler() -> beat_module.LeaderElectionScheduler:
    # Bypasses Scheduler.__init__ (which needs a real app/schedule-file
    # setup) — .tick() itself doesn't touch any instance state before
    # deciding whether to idle or delegate.
    return beat_module.LeaderElectionScheduler.__new__(beat_module.LeaderElectionScheduler)


def test_tick_idles_without_dispatching_when_not_leader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(beat_module, "try_acquire_or_renew_leadership", lambda *a, **k: False)
    monkeypatch.setattr(
        PersistentScheduler,
        "tick",
        lambda self, *a, **k: (_ for _ in ()).throw(AssertionError("must not tick while standby")),
    )

    result = _new_scheduler().tick()

    assert result == beat_module._STANDBY_POLL_SECONDS


def test_tick_delegates_to_the_real_scheduler_when_leader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(beat_module, "try_acquire_or_renew_leadership", lambda *a, **k: True)
    monkeypatch.setattr(PersistentScheduler, "tick", lambda self, *a, **k: 42.0)

    result = _new_scheduler().tick()

    assert result == 42.0
