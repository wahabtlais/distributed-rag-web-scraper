"""Link discovery and filtering (IMPLEMENTATION_PLAN.md Task 3.6,
ARCHITECTURE.md §11.1).

Pure discovery + filtering only. Turning a discovered URL into a `Page`
row and a `q.fetch` dispatch is `ragcrawl.tasks.fetch.admit_and_enqueue`'s
job (already built for seed admission in Task 2.15, and reused here by
`process_page`, Task 3.7) — `extract/` isn't permitted to import `tasks/`
(IMPLEMENTATION_PLAN.md §3.3's module boundary runs the other way).
"""

from dataclasses import dataclass
from fnmatch import fnmatch
from urllib.parse import urljoin, urlsplit

from selectolax.parser import HTMLParser

from ragcrawl.frontier.canonical import canonicalize


@dataclass(frozen=True)
class LinkDiscoveryConfig:
    allow_patterns: list[str] | None = None
    deny_patterns: list[str] | None = None
    max_depth: int | None = None
    same_domain_only: bool = True


def discover_links(
    html: str,
    *,
    page_url: str,
    current_depth: int,
    config: LinkDiscoveryConfig | None = None,
) -> list[str]:
    """Canonicalized, filtered candidate URLs (for ``current_depth + 1``)
    discovered on this one page.

    Cross-page duplicate suppression is admission's job
    (``dedupe.mark_seen``); this only de-duplicates within this single
    page's own link set.
    """
    config = config or LinkDiscoveryConfig()
    if config.max_depth is not None and current_depth + 1 > config.max_depth:
        return []

    try:
        canonical_page_url = canonicalize(page_url)
    except ValueError:
        return []
    page_host = urlsplit(canonical_page_url).netloc

    tree = HTMLParser(html)
    seen: set[str] = set()
    results: list[str] = []

    for node in tree.css("a"):
        rel = (node.attributes.get("rel") or "").split()
        if "nofollow" in rel:
            continue

        href = node.attributes.get("href")
        if not href:
            continue

        try:
            canonical = canonicalize(urljoin(page_url, href))
        except ValueError:
            continue

        if canonical == canonical_page_url or canonical in seen:
            continue
        if config.same_domain_only and urlsplit(canonical).netloc != page_host:
            continue
        if not _passes_patterns(canonical, config.allow_patterns, config.deny_patterns):
            continue

        seen.add(canonical)
        results.append(canonical)

    return results


def _passes_patterns(url: str, allow: list[str] | None, deny: list[str] | None) -> bool:
    if deny and any(fnmatch(url, pattern) for pattern in deny):
        return False
    return not allow or any(fnmatch(url, pattern) for pattern in allow)
