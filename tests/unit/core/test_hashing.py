"""Tests for ragcrawl.core.hashing (IMPLEMENTATION_PLAN.md Task 4.1)."""

import pytest

from ragcrawl.core.hashing import chunk_hash, clean_hash, raw_hash

pytestmark = pytest.mark.unit


def test_identical_content_produces_identical_hash() -> None:
    body = b"<html><body>Some real content here.</body></html>"

    assert raw_hash(body) == raw_hash(body)


def test_whitespace_only_differences_produce_identical_hash() -> None:
    a = b"<html><body>  Some   real content.  </body></html>"
    b = b"<html>\n<body>Some real content.</body>\n</html>"

    assert raw_hash(a) == raw_hash(b)


def test_a_real_word_change_produces_a_different_hash() -> None:
    a = b"<html><body>The quick brown fox.</body></html>"
    b = b"<html><body>The quick brown dog.</body></html>"

    assert raw_hash(a) != raw_hash(b)


def test_rotating_timestamp_produces_identical_hash() -> None:
    a = b"<html><body>Content. Last updated: 2026-01-15T10:00:00Z</body></html>"
    b = b"<html><body>Content. Last updated: 2026-03-22T18:42:07Z</body></html>"

    assert raw_hash(a) == raw_hash(b)


def test_rotating_csrf_token_produces_identical_hash() -> None:
    a = b'<input name="csrf_token" value="abc123def456">'
    b = b'<input name="csrf_token" value="xyz789uvw000">'

    assert raw_hash(a) == raw_hash(b)


def test_clean_hash_is_stable_and_sensitive_to_real_change() -> None:
    assert clean_hash("Some text.") == clean_hash("Some text.")
    assert clean_hash("Some text.") != clean_hash("Different text.")


def test_clean_hash_includes_structured_data() -> None:
    text = "Some text."
    assert clean_hash(text, {"a": 1}) != clean_hash(text, {"a": 2})


def test_chunk_hash_is_stable_and_sensitive_to_real_change() -> None:
    assert chunk_hash("A chunk of text.") == chunk_hash("A chunk of text.")
    assert chunk_hash("A chunk of text.") != chunk_hash("A different chunk.")


def test_hashes_are_stable_across_repeated_calls() -> None:
    body = b"stable content"
    hashes = {raw_hash(body) for _ in range(5)}
    assert len(hashes) == 1
