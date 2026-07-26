"""Tests for ragcrawl.frontier.admission (IMPLEMENTATION_PLAN.md Task 2.6).

Every collaborator (dedupe, robots, breaker, politeness) is monkeypatched
with a mock returning a controlled result, so these tests assert admit()'s
own orchestration logic — order, short-circuiting, outcome mapping — in
isolation from any real Redis/Postgres/network behavior.
"""

import uuid
from unittest.mock import MagicMock

import pytest

import ragcrawl.frontier.admission as admission
from ragcrawl.core.enums import AdmissionOutcome, BreakerState
from ragcrawl.frontier.breaker import BreakerCheckResult
from ragcrawl.frontier.politeness import AcquireResult

pytestmark = pytest.mark.unit

JOB_ID = uuid.uuid4()
URL = "https://example.com/page"


class _FakeSession:
    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def execute(self, *args: object, **kwargs: object) -> None:
        pass

    def commit(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _fake_session_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admission, "_session_factory", lambda: _FakeSession)


@pytest.fixture
def collaborators(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    mocks = {
        "dedupe": MagicMock(return_value=True),
        "unmark": MagicMock(return_value=None),
        "robots": MagicMock(return_value=True),
        "breaker": MagicMock(
            return_value=BreakerCheckResult(allowed=True, state=BreakerState.CLOSED)
        ),
        "politeness": MagicMock(return_value=AcquireResult(granted=True, wait_seconds=0.0)),
    }
    monkeypatch.setattr(admission.dedupe, "mark_seen", mocks["dedupe"])
    monkeypatch.setattr(admission.dedupe, "unmark", mocks["unmark"])
    monkeypatch.setattr(admission.robots, "is_allowed", mocks["robots"])
    monkeypatch.setattr(admission.breaker, "check", mocks["breaker"])
    monkeypatch.setattr(admission.politeness, "try_acquire", mocks["politeness"])
    return mocks


def test_admitted_when_everything_passes(collaborators: dict[str, MagicMock]) -> None:
    result = admission.admit(URL, JOB_ID)

    assert result.outcome == AdmissionOutcome.ADMITTED
    assert result.canonical_url == "https://example.com/page"


def test_duplicate_short_circuits_before_every_later_check(
    collaborators: dict[str, MagicMock],
) -> None:
    collaborators["dedupe"].return_value = False

    result = admission.admit(URL, JOB_ID)

    assert result.outcome == AdmissionOutcome.DUPLICATE
    collaborators["robots"].assert_not_called()
    collaborators["breaker"].assert_not_called()
    collaborators["politeness"].assert_not_called()


def test_robots_denied_short_circuits_before_breaker_and_rate_limit(
    collaborators: dict[str, MagicMock],
) -> None:
    collaborators["robots"].return_value = False

    result = admission.admit(URL, JOB_ID)

    assert result.outcome == AdmissionOutcome.ROBOTS_DENIED
    # This is the task's actual DoD: a robots-denied URL must never reach
    # the breaker or consume a rate-limit token.
    collaborators["breaker"].assert_not_called()
    collaborators["politeness"].assert_not_called()


def test_breaker_open_short_circuits_before_rate_limit(collaborators: dict[str, MagicMock]) -> None:
    collaborators["breaker"].return_value = BreakerCheckResult(
        allowed=False, state=BreakerState.OPEN, retry_after=42.0
    )

    result = admission.admit(URL, JOB_ID)

    assert result.outcome == AdmissionOutcome.BREAKER_OPEN
    assert result.retry_after == 42.0
    collaborators["politeness"].assert_not_called()
    # Retryable outcome — dedupe's mark must be undone so a later retry of
    # this same URL doesn't get rejected as a duplicate of itself.
    collaborators["unmark"].assert_called_once()


def test_rate_limited_when_token_bucket_denies(collaborators: dict[str, MagicMock]) -> None:
    collaborators["politeness"].return_value = AcquireResult(granted=False, wait_seconds=3.5)

    result = admission.admit(URL, JOB_ID)

    assert result.outcome == AdmissionOutcome.RATE_LIMITED
    assert result.retry_after == 3.5
    collaborators["unmark"].assert_called_once()


def test_admitted_and_duplicate_never_unmark(collaborators: dict[str, MagicMock]) -> None:
    """Only the two retryable outcomes (BREAKER_OPEN/RATE_LIMITED) unmark —
    a real ADMITTED or DUPLICATE result has no reason to undo dedupe."""
    admission.admit(URL, JOB_ID)
    collaborators["unmark"].assert_not_called()

    collaborators["dedupe"].return_value = False
    admission.admit(URL, JOB_ID)
    collaborators["unmark"].assert_not_called()


def test_invalid_url_short_circuits_before_every_collaborator(
    collaborators: dict[str, MagicMock],
) -> None:
    result = admission.admit("javascript:alert(1)", JOB_ID)

    assert result.outcome == AdmissionOutcome.INVALID_URL
    collaborators["dedupe"].assert_not_called()
    collaborators["robots"].assert_not_called()
    collaborators["breaker"].assert_not_called()
    collaborators["politeness"].assert_not_called()
