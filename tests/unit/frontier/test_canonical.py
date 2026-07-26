"""Tests for ragcrawl.frontier.canonical (IMPLEMENTATION_PLAN.md Task 2.1)."""

import pytest

from ragcrawl.frontier.canonical import canonicalize, url_hash

pytestmark = pytest.mark.unit

# Every case here is exercised twice: once directly, and once via the
# idempotency property test below (canonicalize(canonicalize(u)) == canonicalize(u)),
# which is the actual DoD for this task.
CASES = [
    # (description, input_url, base, expected)
    ("lowercase scheme and host", "HTTP://EXAMPLE.COM/Path", None, "http://example.com/Path"),
    ("path case preserved", "http://example.com/MixedCase", None, "http://example.com/MixedCase"),
    ("default http port stripped", "http://example.com:80/", None, "http://example.com/"),
    (
        "default https port stripped",
        "https://example.com:443/page",
        None,
        "https://example.com/page",
    ),
    ("non-default port kept", "http://example.com:8080/page", None, "http://example.com:8080/page"),
    ("fragment removed", "http://example.com/page#section", None, "http://example.com/page"),
    (
        "fragment removed with query",
        "http://example.com/page?a=1#x",
        None,
        "http://example.com/page?a=1",
    ),
    (
        "utm_source stripped",
        "http://example.com/p?utm_source=twitter&id=5",
        None,
        "http://example.com/p?id=5",
    ),
    (
        "utm_campaign stripped (prefix match)",
        "http://example.com/p?utm_campaign=x&a=1",
        None,
        "http://example.com/p?a=1",
    ),
    ("gclid stripped", "http://example.com/p?gclid=abc&b=2", None, "http://example.com/p?b=2"),
    ("fbclid stripped", "http://example.com/p?fbclid=abc&b=2", None, "http://example.com/p?b=2"),
    ("ref stripped", "http://example.com/p?ref=homepage&b=2", None, "http://example.com/p?b=2"),
    ("source stripped", "http://example.com/p?source=email&b=2", None, "http://example.com/p?b=2"),
    ("mc_cid stripped", "http://example.com/p?mc_cid=abc&b=2", None, "http://example.com/p?b=2"),
    ("mc_eid stripped", "http://example.com/p?mc_eid=abc&b=2", None, "http://example.com/p?b=2"),
    (
        "all tracking params stripped at once",
        "http://example.com/p?utm_source=x&gclid=y&z=1",
        None,
        "http://example.com/p?z=1",
    ),
    ("query params sorted", "http://example.com/p?b=2&a=1", None, "http://example.com/p?a=1&b=2"),
    (
        "relative path resolved against base",
        "/relative/path",
        "http://example.com/base/",
        "http://example.com/relative/path",
    ),
    (
        "relative link resolved against base",
        "next",
        "http://example.com/a/b/",
        "http://example.com/a/b/next",
    ),
    ("dot-dot traversal resolved", "http://example.com/a/b/../c", None, "http://example.com/a/c"),
    ("dot segment resolved", "http://example.com/a/./b", None, "http://example.com/a/b"),
    ("duplicate slashes collapsed", "http://example.com/a//b", None, "http://example.com/a/b"),
    (
        "trailing slash stripped on non-root path",
        "http://example.com/page/",
        None,
        "http://example.com/page",
    ),
    ("bare root path preserved", "http://example.com/", None, "http://example.com/"),
    ("no-path URL gets root path", "http://example.com", None, "http://example.com/"),
    (
        "unreserved percent-encoding decoded",
        "http://example.com/%7Euser",
        None,
        "http://example.com/~user",
    ),
    (
        "reserved percent-encoding kept, unreserved decoded",
        "http://example.com/%7Euser%2Fpath",
        None,
        "http://example.com/~user%2Fpath",
    ),
    (
        "userinfo preserved",
        "http://user:pass@example.com/page",
        None,
        "http://user:pass@example.com/page",
    ),
]


@pytest.mark.parametrize("description,url,base,expected", CASES, ids=[c[0] for c in CASES])
def test_canonicalize_cases(description: str, url: str, base: str | None, expected: str) -> None:
    assert canonicalize(url, base=base) == expected


@pytest.mark.parametrize("description,url,base,expected", CASES, ids=[c[0] for c in CASES])
def test_canonicalize_is_idempotent(description: str, url: str, base: str, expected: str) -> None:
    once = canonicalize(url, base=base)
    twice = canonicalize(once)
    assert once == twice == expected


def test_idn_host_normalized_to_punycode() -> None:
    # Computed via the same stdlib codec canonicalize() uses internally —
    # this asserts *consistent* punycode normalization, not an independent
    # oracle value (hand-verifying punycode by eye is exactly the kind of
    # thing worth not guessing at).
    expected_host = "café.com".encode("idna").decode("ascii")
    assert canonicalize("http://café.com/") == f"http://{expected_host}/"


@pytest.mark.parametrize("scheme", ["mailto", "ftp", "javascript", "data"])
def test_non_http_schemes_rejected(scheme: str) -> None:
    with pytest.raises(ValueError, match="unsupported URL scheme"):
        canonicalize(f"{scheme}:something")


def test_url_hash_is_forty_char_hex() -> None:
    digest = url_hash("http://example.com/")
    assert len(digest) == 40
    assert all(c in "0123456789abcdef" for c in digest)


def test_url_hash_differs_for_different_canonical_urls() -> None:
    assert url_hash("http://example.com/a") != url_hash("http://example.com/b")


def test_url_hash_is_stable_for_same_input() -> None:
    assert url_hash("http://example.com/a") == url_hash("http://example.com/a")
