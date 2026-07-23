import pytest

from ragcrawl.tasks.app import app

pytestmark = pytest.mark.unit


def test_visibility_timeout_exceeds_every_task_time_limit() -> None:
    visibility_timeout = app.conf.broker_transport_options["visibility_timeout"]
    longest_time_limit = max(
        annotation["time_limit"] for annotation in app.conf.task_annotations.values()
    )
    assert visibility_timeout > longest_time_limit
