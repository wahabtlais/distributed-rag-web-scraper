"""Playwright container smoke test (IMPLEMENTATION_PLAN.md Task 1.8).

Retires ARCHITECTURE.md §22 risk #1 ("Playwright-in-Docker", High/High):
proves Chromium can launch headless and render client-side JavaScript
inside this container, on this machine, with no browser installed on the
host, before any real render logic exists (Phase 2's fetcher/render.py).

Run via `docker run --rm <image>` (see Dockerfile.playwright) or directly
with `python scripts/playwright_smoke.py` if Playwright + Chromium are
installed locally.
"""

import pathlib
import sys

from playwright.sync_api import sync_playwright

EXPECTED_TEXT = "Chromium rendered this inside Docker"
FIXTURE_PATH = pathlib.Path(__file__).parent / "playwright_smoke_fixture.html"
WAIT_TIMEOUT_MS = 10_000


def main() -> int:
    fixture_url = FIXTURE_PATH.resolve().as_uri()

    with sync_playwright() as playwright:
        # --no-sandbox: Chromium's own sandbox needs kernel capabilities
        # (SYS_ADMIN) this container isn't granted; the container itself is
        # the isolation boundary here, so disabling the redundant inner
        # sandbox is preferable to widening container privileges.
        # --disable-dev-shm-usage: Docker's default /dev/shm (64MB) is too
        # small for Chromium's shared memory use and causes crashes on
        # heavier pages; this makes it spill to disk instead.
        browser = playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            page.goto(fixture_url)

            # The fixture's text is injected by JS after a delay, so waiting
            # on it (rather than just on the element's presence) genuinely
            # exercises "wait for the page to finish rendering."
            locator = page.get_by_text(EXPECTED_TEXT)
            locator.wait_for(timeout=WAIT_TIMEOUT_MS)
            text = locator.inner_text()
        finally:
            browser.close()

    print(f"Extracted text: {text!r}")

    if text != EXPECTED_TEXT:
        print(f"FAIL: expected {EXPECTED_TEXT!r}, got {text!r}", file=sys.stderr)
        return 1

    print("OK: Chromium rendered client-side JS inside the container.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
