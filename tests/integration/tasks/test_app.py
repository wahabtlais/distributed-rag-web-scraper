import pytest

from ragcrawl.tasks.app import ping

pytestmark = pytest.mark.integration


def test_ping_round_trips(celery_session_worker) -> None:
    result = ping.delay()
    assert result.get(timeout=10) == "pong"
