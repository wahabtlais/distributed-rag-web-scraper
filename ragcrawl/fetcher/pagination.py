"""Pagination discovery strategies (IMPLEMENTATION_PLAN.md Task 2.14,
ARCHITECTURE.md §11.6).

Three strategies, tried in order, operating on one already-fetched page at
a time: ``<link rel="next">`` -> a configured CSS selector -> URL-pattern
(``?page=N``) enumeration. Every URL this returns enters the frontier
exactly like any other discovered link (Phase 3's link discovery) —
pagination costs the crawling architecture nothing beyond that; the queue
parallelizes the rest for free. Infinite scroll is a *render* strategy
(``ragcrawl.fetcher.recipes``), not a pagination one — it has no discrete
"next URL" at all.
"""

from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from selectolax.parser import HTMLParser

from ragcrawl.frontier.canonical import canonicalize

_PAGE_PARAM = "page"


@dataclass(frozen=True)
class PaginationConfig:
    next_selector: str | None = None  # CSS selector for a "next" control, from site config
    item_selector: str | None = None  # counts listing items, to detect an empty page
    max_pages: int | None = None


def next_page_url(url: str, html: str, config: PaginationConfig | None = None) -> str | None:
    """The next listing page's URL reachable from ``url``/``html``, or
    ``None`` if there isn't one.

    Only ever looks at *this* page — following a multi-page listing to
    its end happens naturally as the crawler discovers and re-fetches
    each returned URL in turn (Phase 3's link discovery), the same way
    any other discovered link is followed.
    """
    config = config or PaginationConfig()
    tree = HTMLParser(html)

    found = _link_rel_next(tree, url) or _css_selector_next(tree, url, config.next_selector)
    if found is not None:
        return found

    if config.item_selector is not None and not tree.css(config.item_selector):
        return None  # this page had no items — stop rather than guess further

    return _url_pattern_next(url, config.max_pages)


def _link_rel_next(tree: HTMLParser, base_url: str) -> str | None:
    node = tree.css_first("link[rel=next]")
    href = node.attributes.get("href") if node is not None else None
    return canonicalize(href, base=base_url) if href else None


def _css_selector_next(tree: HTMLParser, base_url: str, selector: str | None) -> str | None:
    if selector is None:
        return None
    node = tree.css_first(selector)
    href = node.attributes.get("href") if node is not None else None
    return canonicalize(href, base=base_url) if href else None


def _url_pattern_next(url: str, max_pages: int | None) -> str | None:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    raw_page = query.get(_PAGE_PARAM, "1")
    current_page = int(raw_page) if raw_page.isdigit() else 1
    next_page = current_page + 1

    if max_pages is not None and next_page > max_pages:
        return None

    query[_PAGE_PARAM] = str(next_page)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
