"""Shared teardown for ragcrawl.fetcher.render's browser-manager singleton.

Production deliberately keeps one Chromium instance alive for a whole
worker process (Task 2.11 — relaunching per task would be far too slow).
In a test *session*, that same persistence becomes a liability: Playwright's
sync API bridges an internal asyncio loop into the calling thread via a
greenlet, and if that bridge is never torn down, it leaks into whatever
unrelated async code runs later in the same pytest session — confirmed
directly: an ordinary `pytest-asyncio` test failing with "Cannot run the
event loop while another loop is running" purely because an earlier,
completely unrelated test called `render()` and never closed it. Closing
and clearing the singleton after every test avoids this at a small,
test-only performance cost.
"""

import pytest

from ragcrawl.fetcher.render import _manager


@pytest.fixture(autouse=True)
def _close_browser_after_each_test():
    yield
    _manager().close()
    _manager.cache_clear()
