"""Tests for ragcrawl.extract.links (IMPLEMENTATION_PLAN.md Task 3.6)."""

import pytest

from ragcrawl.extract.links import LinkDiscoveryConfig, discover_links

pytestmark = pytest.mark.unit

PAGE_URL = "https://example.com/articles/one"


def test_relative_links_are_resolved_against_page_url() -> None:
    html = '<a href="/articles/two">Two</a><a href="three">Three</a>'

    links = discover_links(html, page_url=PAGE_URL, current_depth=0)

    assert "https://example.com/articles/two" in links
    assert "https://example.com/articles/three" in links


def test_allow_pattern_filters_out_non_matching_links() -> None:
    html = '<a href="/articles/two">Two</a><a href="/blog/post">Blog</a>'
    config = LinkDiscoveryConfig(allow_patterns=["*/articles/*"])

    links = discover_links(html, page_url=PAGE_URL, current_depth=0, config=config)

    assert links == ["https://example.com/articles/two"]


def test_deny_pattern_excludes_matching_links() -> None:
    html = '<a href="/articles/two">Two</a><a href="/admin/secret">Admin</a>'
    config = LinkDiscoveryConfig(deny_patterns=["*/admin/*"])

    links = discover_links(html, page_url=PAGE_URL, current_depth=0, config=config)

    assert links == ["https://example.com/articles/two"]


def test_max_depth_stops_discovery() -> None:
    html = '<a href="/articles/two">Two</a>'
    config = LinkDiscoveryConfig(max_depth=1)

    # current_depth=1 -> next depth would be 2, exceeding max_depth=1
    links = discover_links(html, page_url=PAGE_URL, current_depth=1, config=config)

    assert links == []


def test_max_depth_allows_discovery_up_to_the_limit() -> None:
    html = '<a href="/articles/two">Two</a>'
    config = LinkDiscoveryConfig(max_depth=2)

    links = discover_links(html, page_url=PAGE_URL, current_depth=1, config=config)

    assert links == ["https://example.com/articles/two"]


def test_nofollow_links_are_excluded() -> None:
    html = '<a href="/articles/two" rel="nofollow">Two</a><a href="/articles/three">Three</a>'

    links = discover_links(html, page_url=PAGE_URL, current_depth=0)

    assert links == ["https://example.com/articles/three"]


def test_self_link_is_excluded() -> None:
    html = f'<a href="{PAGE_URL}">Self</a><a href="/articles/two">Two</a>'

    links = discover_links(html, page_url=PAGE_URL, current_depth=0)

    assert links == ["https://example.com/articles/two"]


def test_cross_domain_link_excluded_by_default() -> None:
    html = '<a href="https://other-domain.test/page">External</a>'

    links = discover_links(html, page_url=PAGE_URL, current_depth=0)

    assert links == []


def test_cross_domain_allowed_when_same_domain_only_is_false() -> None:
    html = '<a href="https://other-domain.test/page">External</a>'
    config = LinkDiscoveryConfig(same_domain_only=False)

    links = discover_links(html, page_url=PAGE_URL, current_depth=0, config=config)

    assert links == ["https://other-domain.test/page"]


def test_duplicate_links_on_the_same_page_are_deduplicated() -> None:
    html = '<a href="/articles/two">Two</a><a href="/articles/two">Two again</a>'

    links = discover_links(html, page_url=PAGE_URL, current_depth=0)

    assert links == ["https://example.com/articles/two"]
