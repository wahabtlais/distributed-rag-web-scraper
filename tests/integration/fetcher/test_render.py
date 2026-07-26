"""Integration tests for ragcrawl.fetcher.render (IMPLEMENTATION_PLAN.md Task 2.11).

Runs a real Chromium instance against a tiny local HTTP server serving
tests/integration/fetcher/fixtures/ — no Docker/nginx fixture site exists
yet (that's Task 9.1), so this test builds its own minimal target instead.
"""

import http.server
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ragcrawl.fetcher.render import RenderTimeoutError, _manager, render

pytestmark = pytest.mark.integration

_FIXTURES_DIR = Path(__file__).parent / "fixtures"


class _CountingHandler(http.server.SimpleHTTPRequestHandler):
    """Logs every path actually requested — the empirical proof that a
    blocked resource type never reaches the network at all."""

    requested_paths: list[str] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(_FIXTURES_DIR), **kwargs)

    def do_GET(self) -> None:
        type(self).requested_paths.append(self.path)
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:
        pass  # keep test output quiet


@pytest.fixture
def fixture_server() -> Iterator[str]:
    _CountingHandler.requested_paths = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CountingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


def test_render_extracts_post_js_content(fixture_server: str) -> None:
    result = render(f"{fixture_server}/render_page.html")

    assert "rendered by chromium" in result.html
    assert result.status_code == 200


def test_resource_blocking_prevents_image_and_css_requests(fixture_server: str) -> None:
    render(f"{fixture_server}/render_page.html")

    assert "/render_page.html" in _CountingHandler.requested_paths
    assert "/pixel.png" not in _CountingHandler.requested_paths
    assert "/style.css" not in _CountingHandler.requested_paths


def test_render_timeout_raises_when_wait_selector_never_appears(fixture_server: str) -> None:
    with pytest.raises(RenderTimeoutError):
        render(f"{fixture_server}/render_page.html", wait_selector="#never-exists", timeout_ms=500)


def test_browser_recovers_after_being_killed(fixture_server: str) -> None:
    render(f"{fixture_server}/render_page.html")  # warm up: guarantees a live browser exists
    _manager()._browser.close()  # simulate the browser process dying mid-run

    result = render(f"{fixture_server}/render_page.html")

    assert "rendered by chromium" in result.html
