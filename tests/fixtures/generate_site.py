"""Generates the local, offline nginx fixture site used by the E2E suite
(IMPLEMENTATION_PLAN.md Task 9.1, ARCHITECTURE.md §16.3).

Deliberately generated at test-setup time rather than committed as ~550
static files: the output (`tests/fixtures/site/`) is gitignored, and this
script — the actual committed artifact — regenerates it deterministically
from scratch every run, which is also what makes ``mutate_item`` safe to
call between two crawls of the same test (Task 9.3): it rewrites exactly
one already-generated file in place, nothing else.

Run directly (``python -m tests.fixtures.generate_site``) or import
``generate`` from a pytest fixture before starting the nginx container.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

SITE_ROOT = Path(__file__).parent / "site"

_LISTING_PAGES = 60
_ITEMS_PER_PAGE = 9
_TOTAL_ITEMS = _LISTING_PAGES * _ITEMS_PER_PAGE  # 540 — comfortably over the required 500

# A minimal, syntactically valid single-page PDF (no external library
# needed) — enough for the extractor's "linked document" handling to have
# something real to point at.
_MINIMAL_PDF = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj
4 0 obj<</Length 58>>stream
BT /F1 18 Tf 20 100 Td (Fixture PDF document) Tj ET
endstream
endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
xref
0 6
0000000000 65535 f
trailer<</Size 6/Root 1 0 R>>
startxref
0
%%EOF
"""


def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def _item_page(item_id: int, *, mutated: bool = False) -> str:
    # Every item's body includes its own zero-padded id as a unique,
    # greppable token — this is what the golden set's "exact-identifier
    # lookup" category (Task 10.1) and the incremental-E2E mutation test
    # (Task 9.3) both key off.
    body = (
        f"This fixture item's unique identifier is FIXTURE-ITEM-{item_id:04d}."
        if not mutated
        else (
            f"This fixture item's unique identifier is FIXTURE-ITEM-{item_id:04d}. "
            "This paragraph was rewritten by the incremental-crawl E2E test to "
            "prove change detection produces exactly one new page_version."
        )
    )
    return f"""<!doctype html>
<html><head><title>Item {item_id:04d}</title></head>
<body>
<h1>Item {item_id:04d}</h1>
<p>{body}</p>
</body></html>
"""


def _listing_page(page_no: int) -> str:
    start = (page_no - 1) * _ITEMS_PER_PAGE + 1
    items = "\n".join(
        f'<li><a href="/items/item-{i:04d}.html">Item {i:04d}</a></li>'
        for i in range(start, start + _ITEMS_PER_PAGE)
    )
    next_link = (
        f'<a rel="next" href="/listing/page-{page_no + 1}.html">Next</a>'
        if page_no < _LISTING_PAGES
        else "<span>End of listing</span>"
    )
    return f"""<!doctype html>
<html><head><title>Listing page {page_no}</title></head>
<body>
<h1>Listing — page {page_no} of {_LISTING_PAGES}</h1>
<ul>
{items}
</ul>
{next_link}
</body></html>
"""


_JS_PAGE = """<!doctype html>
<html><head><title>JS-rendered page</title></head>
<body>
<div id="app-ready" data-testid="app-ready">
  Loading placeholder — a plain HTTP GET must not see the real sentence below.
</div>
<script>
  // Runs synchronously during initial parse (no setTimeout) — a raw HTTP
  // GET never executes JavaScript at all, so this still only ever shows
  // up under a real Playwright render, without depending on the render
  // pipeline waiting past `domcontentloaded` for a delayed callback (the
  // fetcher's default render strategy for a URL with no matching
  // config/sites.yaml recipe doesn't wait for anything beyond that event —
  // see docs/DECISIONS.md). The sentinel is assembled from separate
  // pieces, not written as one literal string, so a plain HTTP GET of
  // this page's raw source can't find it via simple substring search either.
  var sentinel = ["FIXTURE", "JS", "SENTINEL"].join("-");
  var el = document.getElementById("app-ready");
  el.textContent = "This sentence, containing " + sentinel + ", only exists after JavaScript executes.";
</script>
</body></html>
"""

_TABLES_PAGE = """<!doctype html>
<html><head><title>Complex tables</title></head>
<body>
<h1>Quarterly results</h1>
<table>
<thead>
  <tr><th>Region</th><th>Q1</th><th>Q2</th><th>Q3</th><th>Q4</th></tr>
</thead>
<tbody>
  <tr><td>North</td><td>120</td><td>135</td><td>128</td><td>150</td></tr>
  <tr><td>South</td><td>90</td><td>95</td><td>101</td><td>110</td></tr>
  <tr><td>East</td><td>60</td><td>58</td><td>70</td><td>75</td></tr>
  <tr><td>West</td><td>200</td><td>210</td><td>195</td><td>230</td></tr>
</tbody>
</table>
<table>
<caption>Nested header example</caption>
<thead>
  <tr><th rowspan="2">Product</th><th colspan="2">2025</th><th colspan="2">2026</th></tr>
  <tr><th>Units</th><th>Revenue</th><th>Units</th><th>Revenue</th></tr>
</thead>
<tbody>
  <tr><td>Widget</td><td>1000</td><td>$50,000</td><td>1200</td><td>$61,000</td></tr>
</tbody>
</table>
</body></html>
"""

_MALFORMED_PAGE = """<!doctype html>
<html>
<head><title>Malformed page</title></head>
<body>
<h1>Deliberately malformed HTML
<p>Unclosed paragraph and mismatched tags follow, containing the token
FIXTURE-MALFORMED-BODY-TEXT so a test can confirm this content survived
extraction.
<div><span>Nested without closing
<ul><li>Item one<li>Item two</ul>
Some trailing text with a stray </b> closing tag that was never opened.
</body>
</html>
"""

_PDF_LINK_PAGE = """<!doctype html>
<html><head><title>Linked document</title></head>
<body>
<h1>A page linking a PDF</h1>
<p>See the <a href="/docs/sample.pdf">fixture PDF document</a> for details.</p>
</body></html>
"""

_INDEX_PAGE = """<!doctype html>
<html><head><title>Fixture site</title></head>
<body>
<h1>Distributed RAG Web Scraper — offline fixture site</h1>
<ul>
<li><a href="/listing/page-1.html">Paginated listing (540 items across 60 pages)</a></li>
<li><a href="/js/app.html">JS-rendered page</a></li>
<li><a href="/tables.html">Complex tables</a></li>
<li><a href="/pdf-link.html">Page linking a PDF</a></li>
<li><a href="/malformed.html">Malformed HTML</a></li>
<li><a href="/private/secret.html">Private (robots.txt-disallowed) page</a></li>
</ul>
</body></html>
"""

# /private/ is deliberately disallowed by robots.txt but IS linked from the
# index page — the crawler must discover the URL (proving discovery isn't
# the reason it's skipped) and then decline to fetch it specifically
# because robots.txt says so, which is what Task 9.1's DoD actually checks.
_PRIVATE_PAGE = """<!doctype html>
<html><head><title>Private — must never be fetched</title></head>
<body><h1>If the crawler fetched this, robots.txt was not honoured.</h1></body></html>
"""

_ROBOTS_TXT = """User-agent: *
Disallow: /private/
Crawl-delay: 0
"""


def generate() -> None:
    if SITE_ROOT.exists():
        shutil.rmtree(SITE_ROOT)

    _write(SITE_ROOT / "robots.txt", _ROBOTS_TXT)
    _write(SITE_ROOT / "index.html", _INDEX_PAGE)
    _write(SITE_ROOT / "js" / "app.html", _JS_PAGE)
    _write(SITE_ROOT / "tables.html", _TABLES_PAGE)
    _write(SITE_ROOT / "malformed.html", _MALFORMED_PAGE)
    _write(SITE_ROOT / "pdf-link.html", _PDF_LINK_PAGE)
    _write(SITE_ROOT / "docs" / "sample.pdf", _MINIMAL_PDF)
    _write(SITE_ROOT / "private" / "secret.html", _PRIVATE_PAGE)

    for page_no in range(1, _LISTING_PAGES + 1):
        _write(SITE_ROOT / "listing" / f"page-{page_no}.html", _listing_page(page_no))
    for item_id in range(1, _TOTAL_ITEMS + 1):
        _write(SITE_ROOT / "items" / f"item-{item_id:04d}.html", _item_page(item_id))


def mutate_item(item_id: int) -> None:
    """Rewrites a single already-generated item page in place — the
    versioning E2E test's change-detection trigger (Task 9.3)."""
    path = SITE_ROOT / "items" / f"item-{item_id:04d}.html"
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist — call generate() first")
    _write(path, _item_page(item_id, mutated=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutate-item", type=int, default=None)
    args = parser.parse_args()

    generate()
    if args.mutate_item is not None:
        mutate_item(args.mutate_item)
