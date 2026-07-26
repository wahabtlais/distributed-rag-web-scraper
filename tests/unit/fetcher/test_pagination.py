"""Tests for ragcrawl.fetcher.pagination (IMPLEMENTATION_PLAN.md Task 2.14)."""

import pytest

from ragcrawl.fetcher.pagination import PaginationConfig, next_page_url

pytestmark = pytest.mark.unit

URL = "https://example.com/listing"


def test_link_rel_next_is_tried_first() -> None:
    html = '<html><head><link rel="next" href="/listing?page=2"></head><body></body></html>'

    assert next_page_url(URL, html) == "https://example.com/listing?page=2"


def test_configured_css_selector_is_used_when_no_link_rel_next() -> None:
    html = '<html><body><a class="next-page" href="/listing?page=2">Next</a></body></html>'
    config = PaginationConfig(next_selector="a.next-page")

    assert next_page_url(URL, html, config) == "https://example.com/listing?page=2"


def test_css_selector_ignored_when_link_rel_next_present() -> None:
    html = (
        '<html><head><link rel="next" href="/listing?page=2"></head>'
        '<body><a class="next-page" href="/listing?page=99">Next</a></body></html>'
    )
    config = PaginationConfig(next_selector="a.next-page")

    assert next_page_url(URL, html, config) == "https://example.com/listing?page=2"


def test_url_pattern_enumeration_is_the_fallback() -> None:
    html = "<html><body>no next link here</body></html>"

    assert next_page_url(URL, html) == "https://example.com/listing?page=2"


def test_url_pattern_enumeration_increments_an_existing_page_param() -> None:
    html = "<html><body>no next link here</body></html>"

    assert next_page_url(f"{URL}?page=5", html) == "https://example.com/listing?page=6"


def test_url_pattern_enumeration_respects_max_pages() -> None:
    html = "<html><body>no next link here</body></html>"
    config = PaginationConfig(max_pages=5)

    assert next_page_url(f"{URL}?page=5", html, config) is None


def test_url_pattern_enumeration_halts_on_an_empty_page() -> None:
    html = '<html><body><div class="other">nothing relevant</div></body></html>'
    config = PaginationConfig(item_selector=".item")

    assert next_page_url(URL, html, config) is None


def test_url_pattern_enumeration_continues_while_items_are_present() -> None:
    html = '<html><body><div class="item">a</div><div class="item">b</div></body></html>'
    config = PaginationConfig(item_selector=".item")

    assert next_page_url(URL, html, config) == "https://example.com/listing?page=2"


def test_no_strategy_matches_returns_none_only_when_max_pages_exhausted() -> None:
    html = "<html><body>no next link here</body></html>"
    config = PaginationConfig(max_pages=1)

    assert next_page_url(URL, html, config) is None
