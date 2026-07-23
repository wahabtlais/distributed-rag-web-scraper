import pytest

from ragcrawl.tasks.app import app, ping

pytestmark = pytest.mark.integration


@pytest.fixture
def celery_app():
    return app  # use our real, fully-configured app — not a throwaway one


@pytest.fixture
def celery_worker_parameters():
    return {
        "queues": ("q.fetch",),  # matches where `ping` is routed
        # celery.contrib.testing.worker asserts the legacy "celery.ping"
        # task is registered before starting; Celery 5.6 no longer
        # registers it (worker ping is done via remote control instead),
        # so that sanity check itself is broken on this version — skip it.
        "perform_ping_check": False,
    }


def test_ping_round_trips(celery_worker) -> None:
    result = ping.delay()
    assert result.get(timeout=10) == "pong"
