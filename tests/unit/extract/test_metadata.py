"""Tests for ragcrawl.extract.metadata (IMPLEMENTATION_PLAN.md Task 3.4)."""

import pytest

from ragcrawl.extract.metadata import extract_metadata

pytestmark = pytest.mark.unit


def test_extracts_open_graph_tags() -> None:
    html = """
    <meta property="og:title" content="A Title">
    <meta property="og:description" content="A description">
    """
    result = extract_metadata(html)

    assert result.open_graph == {"og:title": "A Title", "og:description": "A description"}


def test_extracts_json_ld() -> None:
    html = """
    <script type="application/ld+json">
    {"@type": "Article", "author": "Jane Doe"}
    </script>
    """
    result = extract_metadata(html)

    assert result.json_ld == [{"@type": "Article", "author": "Jane Doe"}]


def test_extracts_standard_meta_author_and_canonical() -> None:
    html = """
    <meta name="author" content="John Smith">
    <meta name="article:published_time" content="2026-01-15">
    <link rel="canonical" href="https://example.com/canonical-page">
    """
    result = extract_metadata(html)

    assert result.author == "John Smith"
    assert result.publish_date == "2026-01-15"
    assert result.canonical_url == "https://example.com/canonical-page"


def test_missing_metadata_degrades_gracefully() -> None:
    result = extract_metadata("<html><body><p>just a page</p></body></html>")

    assert result.open_graph == {}
    assert result.json_ld == []
    assert result.author is None
    assert result.publish_date is None
    assert result.canonical_url is None
    assert result.language == "en"  # default, no lang attribute and no fallback text given


def test_language_uses_declared_html_lang_attribute() -> None:
    result = extract_metadata('<html lang="fr-FR"><body>bonjour</body></html>')

    assert result.language == "fr"


def test_language_falls_back_to_detection_from_text() -> None:
    text = "Ceci est une phrase entièrement écrite en français pour le test."
    result = extract_metadata("<html><body></body></html>", fallback_text=text)

    assert result.language == "fr"


def test_lists_preserved_as_structure_not_flattened() -> None:
    html = """
    <ul><li>first</li><li>second</li></ul>
    <ol><li>one</li><li>two</li><li>three</li></ol>
    """
    result = extract_metadata(html)

    assert len(result.lists) == 2
    unordered, ordered = result.lists
    assert unordered.ordered is False
    assert unordered.items == ["first", "second"]
    assert ordered.ordered is True
    assert ordered.items == ["one", "two", "three"]


def test_nested_list_is_not_double_counted() -> None:
    html = "<ul><li>a</li><li>b<ul><li>nested</li></ul></li><li>c</li></ul>"

    result = extract_metadata(html)

    assert len(result.lists) == 1
    assert result.lists[0].items == ["a", "b", "c"]


def test_code_blocks_round_trip_byte_identical() -> None:
    code = "def f():\n    return 1\n\n# a comment with special chars: <>&\"'"
    html = f'<pre><code class="language-python">{code}</code></pre>'

    result = extract_metadata(html)

    assert len(result.code_blocks) == 1
    assert result.code_blocks[0].text == code
    assert result.code_blocks[0].language == "python"


def test_code_block_without_language_class_has_none_language() -> None:
    html = "<pre><code>plain code</code></pre>"

    result = extract_metadata(html)

    assert result.code_blocks[0].language is None
