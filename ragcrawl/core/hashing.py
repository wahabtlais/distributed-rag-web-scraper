"""Content hashing and normalization (IMPLEMENTATION_PLAN.md Task 4.1,
ARCHITECTURE.md §12.4).

Hashes stable against noise but sensitive to real change — the mechanism
that lets Task 4.2's three-tier change detection tell "this page is
identical" from "this page rotated a timestamp", which otherwise looks
identical to a real edit.
"""

import hashlib
import json
import re
from typing import Any

# Common dynamic elements that change on every fetch without representing
# a real content change — stripped before hashing so a rotating
# timestamp/nonce/CSRF/session id doesn't manufacture a spurious "changed"
# result (ARCHITECTURE.md §12.4's whole reason for existing).
_DYNAMIC_PATTERNS = (
    # HTML attribute form: name="csrf_token" value="...".
    re.compile(
        r'name=["\']?(csrf[-_]?token|nonce|session[-_]?id)["\']?\s+value=["\']?[\w.-]+["\']?',
        re.IGNORECASE,
    ),
    # JS-object/query-param form: csrf_token: "..." / csrf_token=....
    re.compile(
        r'(csrf[-_]?token|nonce|session[-_]?id)["\']?\s*[:=]\s*["\']?[\w.-]+', re.IGNORECASE
    ),
    re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?\b"),
    re.compile(r"\b(last updated|updated on|generated at)\s*:?\s*[^\n<]{1,50}", re.IGNORECASE),
)
_WHITESPACE_RE = re.compile(r"\s+")
_TAG_ADJACENT_SPACE_RE = re.compile(r"(?<=>)\s+|\s+(?=<)")


def _normalize(text: str) -> str:
    for pattern in _DYNAMIC_PATTERNS:
        text = pattern.sub("", text)
    text = _WHITESPACE_RE.sub(" ", text)
    text = _TAG_ADJACENT_SPACE_RE.sub("", text)
    return text.strip()


def raw_hash(body: bytes) -> str:
    """SHA-256 over the normalized raw response body."""
    text = body.decode("utf-8", errors="replace")
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()


def clean_hash(extracted_text: str, structured_data: dict[str, Any] | None = None) -> str:
    """SHA-256 over normalized extracted text plus structured content."""
    payload = _normalize(extracted_text)
    if structured_data:
        payload += json.dumps(structured_data, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def chunk_hash(text: str) -> str:
    """SHA-256 over normalized chunk text — the mechanism behind
    incremental re-embedding (ARCHITECTURE.md §13's chunk-hash diff)."""
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()
