"""URL canonicalization and hashing (IMPLEMENTATION_PLAN.md Task 2.1).

The highest-leverage function in the crawler (ARCHITECTURE.md §11.1): every
dedupe check, politeness token, and version comparison keys off this
function's output. Pure functions only — no I/O, no Redis, no DB.
"""

import contextlib
import hashlib
import posixpath
import re
from urllib.parse import SplitResult, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

_DEFAULT_PORTS = {"http": "80", "https": "443"}
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAM_NAMES = {"gclid", "fbclid", "ref", "source", "mc_cid", "mc_eid"}

# Any percent-encoded byte, so it can be checked against the "unreserved"
# set (RFC 3986 §2.3) — the only bytes safe to decode without changing the
# URL's meaning (e.g. %2F must stay encoded; it means '/', not a path
# separator, once decoded).
_PERCENT_ENCODED = re.compile(rb"%([0-9A-Fa-f]{2})")
_UNRESERVED_BYTES = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def canonicalize(url: str, base: str | None = None) -> str:
    """Normalize a URL to a canonical form.

    Applies, in order: relative resolution against ``base``, scheme/host
    lowercasing, default-port stripping, IDN normalization, safe
    percent-decoding, path normalization (``.``/``..`` resolution,
    trailing-slash convention), fragment removal, tracking-param
    stripping, and query-param sorting.

    Note: this function does not parse HTML. Preferring a page's
    ``<link rel="canonical">`` over its fetched URL is the caller's
    responsibility (e.g. ``canonicalize(canonical_href, base=fetched_url)``)
    — this module only ever normalizes whatever URL string it's given.

    Raises:
        ValueError: if the resolved URL's scheme is not http/https, or it
            has no host.
    """
    if base is not None:
        url = urljoin(base, url)

    parts = urlsplit(url)

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme: {parts.scheme!r}")

    host = _normalize_host(parts.hostname)
    netloc = _rebuild_netloc(parts, host, scheme)
    path = _normalize_path(parts.path)
    query = _normalize_query(parts.query)

    return urlunsplit((scheme, netloc, path, query, ""))


def url_hash(canonical: str) -> str:
    """SHA-1 hex digest of an already-canonical URL — the frontier dedupe key."""
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()


def _normalize_host(hostname: str | None) -> str:
    if not hostname:
        raise ValueError("URL has no host")
    host = hostname.lower()
    # Already ASCII, or not a label the stdlib codec accepts (e.g. a bare
    # single-label host) — normalize nothing further rather than fail
    # canonicalization over a host we can't improve on.
    with contextlib.suppress(UnicodeError):
        host = host.encode("idna").decode("ascii")
    return host


def _rebuild_netloc(parts: SplitResult, host: str, scheme: str) -> str:
    netloc = host
    if parts.port is not None and str(parts.port) != _DEFAULT_PORTS[scheme]:
        netloc = f"{host}:{parts.port}"
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += f":{parts.password}"
        netloc = f"{userinfo}@{netloc}"
    return netloc


def _decode_unreserved(match: re.Match[bytes]) -> bytes:
    byte = bytes.fromhex(match.group(1).decode())
    return byte if byte[0] in _UNRESERVED_BYTES else match.group(0)


def _normalize_path(path: str) -> str:
    decoded = _PERCENT_ENCODED.sub(_decode_unreserved, path.encode("utf-8")).decode(
        "utf-8", errors="replace"
    )
    if not decoded:
        return "/"

    normalized = posixpath.normpath(decoded)
    if normalized == ".":
        normalized = "/"

    # Trailing-slash convention: strip exactly one, except for the bare root.
    if normalized != "/" and normalized.endswith("/"):
        normalized = normalized.rstrip("/")

    return normalized


def _normalize_query(query: str) -> str:
    pairs = parse_qsl(query, keep_blank_values=True)
    kept = [
        (key, value)
        for key, value in pairs
        if key.lower() not in _TRACKING_PARAM_NAMES
        and not key.lower().startswith(_TRACKING_PARAM_PREFIXES)
    ]
    kept.sort()
    return urlencode(kept)
