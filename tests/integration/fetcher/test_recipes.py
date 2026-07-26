"""Integration tests for recipe-driven render strategies
(IMPLEMENTATION_PLAN.md Task 2.12) — exercises ragcrawl.fetcher.render's
``infinite_scroll``/``click_more`` execution against real fixture pages
served over local HTTP, with a real Chromium instance.
"""

import http.server
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from ragcrawl.fetcher.recipes import ClickMoreParams, InfiniteScrollParams, Recipe
from ragcrawl.fetcher.render import render

pytestmark = pytest.mark.integration

_FIXTURES_DIR = Path(__file__).parent / "fixtures"
_EXPECTED_ITEM_COUNT = 20


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, directory=str(_FIXTURES_DIR), **kwargs)  # type: ignore[arg-type]

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def fixture_server() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


def test_infinite_scroll_reaches_the_expected_item_count(fixture_server: str) -> None:
    recipe = Recipe(
        pattern="*",
        strategy="infinite_scroll",
        infinite_scroll=InfiniteScrollParams(
            scroll_pause_seconds=0.1, max_scrolls=10, stability_checks=2
        ),
    )

    result = render(f"{fixture_server}/infinite_scroll.html", recipe=recipe)

    assert result.html.count('class="item"') == _EXPECTED_ITEM_COUNT


def test_click_more_reaches_the_expected_item_count(fixture_server: str) -> None:
    recipe = Recipe(
        pattern="*",
        strategy="click_more",
        click_more=ClickMoreParams(selector="button.load-more", max_clicks=10),
    )

    result = render(f"{fixture_server}/click_more.html", recipe=recipe)

    assert result.html.count("<div>item ") == _EXPECTED_ITEM_COUNT
