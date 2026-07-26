"""Tests for ragcrawl.extract.boilerplate (IMPLEMENTATION_PLAN.md Task 3.1)."""

import pytest

from ragcrawl.extract.boilerplate import ExtractionStrategy, extract_main_content

pytestmark = pytest.mark.unit

_ARTICLE_HTML = f"""
<html><body>
<nav>Home | About | Contact</nav>
<article>
<h1>A Real Article Title</h1>
<h2>Section One</h2>
<p>{"This is a substantial paragraph of real article content. " * 20}</p>
</article>
<footer>Copyright 2026</footer>
</body></html>
"""

_SPA_SHELL_HTML = """
<html><body>
<div id="root">Loading application, please wait…</div>
<script>/* app bundle would render here client-side */</script>
</body></html>
"""

_MALFORMED_HTML = """
<html><body><p>Unclosed paragraph <div>stray div <span>nested
</body>
"""


def test_article_page_uses_trafilatura_tier() -> None:
    result = extract_main_content(_ARTICLE_HTML)

    assert result.strategy == ExtractionStrategy.TRAFILATURA
    assert "substantial paragraph" in result.text
    assert "Home | About | Contact" not in result.text
    assert any(h.text == "A Real Article Title" for h in result.headings)


def test_spa_shell_falls_through_every_tier_without_raising() -> None:
    result = extract_main_content(_SPA_SHELL_HTML)

    # Too little real content for trafilatura or the structural tier to
    # accept — falls all the way to body-minus-chrome, which still finds
    # the placeholder text without leaking the script's own contents.
    assert result.strategy == ExtractionStrategy.BODY_MINUS_CHROME
    assert "Loading application" in result.text
    assert "app bundle" not in result.text


def test_malformed_html_does_not_raise() -> None:
    result = extract_main_content(_MALFORMED_HTML)

    assert "Unclosed paragraph" in result.text
    assert "stray div" in result.text


def test_listing_page_structural_tier_picks_main_over_nav_and_footer() -> None:
    html = f"""
    <html><body>
    <nav>Home | Categories | Cart</nav>
    <main><h1>Listing</h1><p>{"item description text here. " * 10}</p></main>
    <footer>Site footer text</footer>
    </body></html>
    """
    result = extract_main_content(html)

    assert "Home | Categories | Cart" not in result.text
    assert "Site footer text" not in result.text


def test_docs_page_preserves_heading_hierarchy() -> None:
    html = f"""
    <html><body><article>
    <h1>Docs Title</h1>
    <h2>Getting Started</h2>
    <p>{"Installation instructions and setup details. " * 15}</p>
    <h3>Advanced Usage</h3>
    <p>{"More detailed configuration options explained here. " * 15}</p>
    </article></body></html>
    """
    result = extract_main_content(html)

    levels = [(h.level, h.text) for h in result.headings]
    assert levels == [(1, "Docs Title"), (2, "Getting Started"), (3, "Advanced Usage")]


def test_no_fixture_returns_empty_content() -> None:
    for html in (_ARTICLE_HTML, _SPA_SHELL_HTML, _MALFORMED_HTML):
        assert extract_main_content(html).text != ""
