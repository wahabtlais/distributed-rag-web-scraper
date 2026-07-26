"""Playwright render adapter — bounded-resource browser lifecycle
(IMPLEMENTATION_PLAN.md Task 2.11, ARCHITECTURE.md §10.5, §11.5).

One persistent Chromium instance per worker process (launching a browser
is expensive; a worker only ever needs one), a fresh browser *context* per
page (real isolation — separate cookie jars/storage — without relaunch
cost), and aggressive resource blocking (images/fonts/media/stylesheets
never touch the network, a documented 3-5x speedup). The browser survives
across renders; `--max-tasks-per-child=50` (entrypoint.sh, Task 1.8) is
what actually bounds its memory growth, by recycling the whole worker
process periodically — this module's job is just to make each individual
render fast and correctly isolated.
"""

import asyncio
import contextlib
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from playwright.sync_api import Browser, Page, Playwright, Route, sync_playwright

from ragcrawl.core.config import get_settings
from ragcrawl.fetcher.recipes import ClickMoreParams, InfiniteScrollParams, Recipe

_BLOCKED_RESOURCE_TYPES = {"image", "font", "media", "stylesheet"}


@contextlib.contextmanager
def _windows_proactor_loop() -> Iterator[None]:
    """Playwright's driver launch spawns a subprocess via asyncio, which
    Windows' ``SelectorEventLoop`` can't do — but that's exactly the policy
    ``ragcrawl.core.db`` sets process-wide on Windows, for psycopg's async
    mode. In production these two never share a process (Playwright only
    runs in render-worker, which never uses the async DB engine); a local
    test suite importing both is the only place they'd collide. Scoped,
    restored swap here — not a competing global override — so neither
    module's Windows-only requirement fights the other's.
    """
    if sys.platform != "win32":
        yield
        return
    previous = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(previous)


class RenderTimeoutError(Exception):
    """Raised when a page fails to reach the required state within the hard timeout."""


@dataclass(frozen=True)
class RenderResult:
    final_url: str
    html: str
    status_code: int | None


def _block_heavy_resources(route: Route) -> None:
    if route.request.resource_type in _BLOCKED_RESOURCE_TYPES:
        route.abort()
    else:
        route.continue_()


class _BrowserManager:
    """Owns the one Playwright/Chromium instance for this worker process.

    A plain class (not a module-level tuple of globals) so ``restart()``
    can atomically replace both the driver and the browser together —
    ARCHITECTURE.md §22 risk #1 requires recovering from a crashed
    browser without restarting the whole worker process.
    """

    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    def browser(self) -> Browser:
        if self._browser is None or not self._browser.is_connected():
            self.restart()
        assert self._browser is not None  # narrows for mypy; set by restart()
        return self._browser

    def restart(self) -> None:
        self.close()
        with _windows_proactor_loop():
            self._playwright = sync_playwright().start()
        # Same launch args as the Task 1.8 smoke test: --no-sandbox because
        # the container itself is the isolation boundary (Chromium's own
        # sandbox needs a kernel capability this container isn't granted);
        # --disable-dev-shm-usage because Docker's default 64MB /dev/shm is
        # too small for Chromium and causes crashes without it.
        self._browser = self._playwright.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
        )

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None


@lru_cache
def _manager() -> _BrowserManager:
    return _BrowserManager()


def _run_infinite_scroll(page: Page, params: InfiniteScrollParams) -> None:
    """Scroll to the bottom repeatedly, up to ``max_scrolls`` times, giving
    lazy-loaded content ``scroll_pause_seconds`` to arrive after each
    scroll. Stops early once the page height stops growing for
    ``stability_checks`` consecutive scrolls — a page can't grow forever,
    and waiting out the full budget on a page that's already fully loaded
    wastes an entire crawl's worth of render time.
    """
    previous_height = 0
    stable_count = 0
    for _ in range(params.max_scrolls):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(params.scroll_pause_seconds * 1000)
        current_height = page.evaluate("document.body.scrollHeight")
        if current_height <= previous_height:
            stable_count += 1
            if stable_count >= params.stability_checks:
                return
        else:
            stable_count = 0
        previous_height = current_height


def _run_click_more(page: Page, params: ClickMoreParams | None) -> None:
    """Click a "load more" control repeatedly until it disappears, becomes
    hidden, or ``max_clicks`` is reached."""
    if params is None:
        return
    locator = page.locator(params.selector)
    for _ in range(params.max_clicks):
        if locator.count() == 0 or not locator.first.is_visible():
            return
        locator.first.click()
        page.wait_for_timeout(300)


def render(
    url: str,
    *,
    recipe: Recipe | None = None,
    wait_selector: str | None = None,
    timeout_ms: int | None = None,
) -> RenderResult:
    """Render ``url`` in a fresh, isolated browser context and return the
    post-JS DOM.

    ``recipe`` drives ``infinite_scroll``/``click_more``/``network_idle``
    strategies (``ragcrawl.fetcher.recipes``); ``wait_selector`` is an
    independent override, applied regardless of (or without) a recipe —
    it also fills in for a ``wait_selector``-strategy recipe when not
    given explicitly. ``timeout_ms`` defaults to ``Settings.render_timeout_s``
    (the hard 30s ceiling from ARCHITECTURE.md §10.5); the override exists
    so tests can exercise the timeout path in milliseconds instead of real
    seconds.

    Raises ``RenderTimeoutError`` if the page doesn't finish loading (or
    the given selector never appears) within the timeout. The page — and
    the context that owns it — is always closed, even on failure, so a
    timed-out render can never leak a page handle.
    """
    timeout = timeout_ms if timeout_ms is not None else int(get_settings().render_timeout_s * 1000)
    effective_wait_selector = wait_selector
    wait_until = "domcontentloaded"
    if recipe is not None:
        if recipe.strategy == "wait_selector" and effective_wait_selector is None:
            effective_wait_selector = recipe.wait_selector
        elif recipe.strategy == "network_idle":
            wait_until = "networkidle"

    browser = _manager().browser()
    context = browser.new_context()
    try:
        page = context.new_page()
        page.route("**/*", _block_heavy_resources)
        try:
            response = page.goto(url, timeout=timeout, wait_until=wait_until)  # type: ignore[arg-type]
            if effective_wait_selector is not None:
                page.locator(effective_wait_selector).wait_for(timeout=timeout)
            if recipe is not None and recipe.strategy == "infinite_scroll":
                _run_infinite_scroll(page, recipe.infinite_scroll or InfiniteScrollParams())
            elif recipe is not None and recipe.strategy == "click_more":
                _run_click_more(page, recipe.click_more)
            return RenderResult(
                final_url=page.url,
                html=page.content(),
                status_code=response.status if response is not None else None,
            )
        except Exception as exc:
            raise RenderTimeoutError(f"render of {url!r} did not settle in time") from exc
        finally:
            page.close()
    finally:
        context.close()
