"""Linked document (PDF) discovery and text extraction (IMPLEMENTATION_PLAN.md
Task 3.3, ARCHITECTURE.md §12.2).

Pure functions — no DB writes here. Persisting a `Document` row needs a
`page_version_id`, and `page_versions` rows don't exist until Phase 4's
version writer (see docs/DECISIONS.md's Task 2.10 entry for the full
reasoning); the caller (Task 3.7's `process_page`) carries these results
forward the same way it already carries raw HTML.
"""

from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urljoin, urlsplit

from pypdf import PdfReader
from pypdf._encryption import PasswordType
from selectolax.parser import HTMLParser

from ragcrawl.core.enums import DocType, ExtractionStatus

_MAX_PDF_BYTES = 10 * 1024 * 1024
_MAX_PAGES = 2000  # guards against a maliciously (or accidentally) huge page count


@dataclass(frozen=True)
class DiscoveredDocument:
    url: str
    doc_type: DocType


@dataclass(frozen=True)
class DocumentExtractionResult:
    extracted_text: str | None
    page_count: int | None
    status: ExtractionStatus


def discover_linked_documents(html: str, base_url: str) -> list[DiscoveredDocument]:
    """Same-domain PDF links on this one page (depth-1 by construction —
    this only ever looks at links present on the page it's given)."""
    base_host = urlsplit(base_url).netloc
    tree = HTMLParser(html)
    discovered: list[DiscoveredDocument] = []
    seen: set[str] = set()

    for node in tree.css("a"):
        href = node.attributes.get("href")
        if not href or not href.split("?")[0].split("#")[0].lower().endswith(".pdf"):
            continue
        try:
            absolute = urljoin(base_url, href)
        except ValueError:
            continue
        if absolute in seen or urlsplit(absolute).netloc != base_host:
            continue
        seen.add(absolute)
        discovered.append(DiscoveredDocument(url=absolute, doc_type=DocType.PDF))

    return discovered


def extract_pdf_text(body: bytes) -> DocumentExtractionResult:
    """Extracts text from a PDF's raw bytes.

    Never raises: oversized, encrypted (with no recoverable empty
    password), page-count-bomb, image-only, or corrupt PDFs are recorded
    via ``status`` rather than failing the containing page's processing.
    """
    if len(body) > _MAX_PDF_BYTES:
        return DocumentExtractionResult(None, None, ExtractionStatus.SKIPPED)

    try:
        reader = PdfReader(BytesIO(body))
        if reader.is_encrypted and reader.decrypt("") == PasswordType.NOT_DECRYPTED:
            return DocumentExtractionResult(None, None, ExtractionStatus.SKIPPED)

        page_count = len(reader.pages)
        if page_count > _MAX_PAGES:
            return DocumentExtractionResult(None, page_count, ExtractionStatus.SKIPPED)

        text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    except Exception:
        return DocumentExtractionResult(None, None, ExtractionStatus.FAILED)

    if not text:
        return DocumentExtractionResult(None, page_count, ExtractionStatus.SKIPPED)  # image-only
    return DocumentExtractionResult(text, page_count, ExtractionStatus.SUCCESS)
