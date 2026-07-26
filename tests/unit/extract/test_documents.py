"""Tests for ragcrawl.extract.documents (IMPLEMENTATION_PLAN.md Task 3.3)."""

from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter

from ragcrawl.core.enums import ExtractionStatus
from ragcrawl.extract.documents import (
    discover_linked_documents,
    extract_pdf_text,
)
from tests.unit.extract._pdf_helpers import make_blank_image_only_pdf, make_minimal_pdf

pytestmark = pytest.mark.unit


def _encrypt(pdf_bytes: bytes, password: str = "secret123") -> bytes:
    reader = PdfReader(BytesIO(pdf_bytes))
    writer = PdfWriter()
    writer.append(reader)
    writer.encrypt(user_password=password, owner_password="owner-" + password)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_text_pdf_extracts_successfully() -> None:
    result = extract_pdf_text(make_minimal_pdf("Hello PDF World"))

    assert result.status == ExtractionStatus.SUCCESS
    assert result.extracted_text is not None
    assert "Hello PDF World" in result.extracted_text
    assert result.page_count == 1


def test_oversized_pdf_is_rejected() -> None:
    oversized = make_minimal_pdf("x") + b"\x00" * (10 * 1024 * 1024 + 1)

    result = extract_pdf_text(oversized)

    assert result.status == ExtractionStatus.SKIPPED
    assert result.extracted_text is None


def test_encrypted_pdf_is_skipped_not_fatal() -> None:
    result = extract_pdf_text(_encrypt(make_minimal_pdf("secret")))

    assert result.status == ExtractionStatus.SKIPPED
    assert result.extracted_text is None


def test_corrupt_pdf_is_handled_without_raising() -> None:
    result = extract_pdf_text(b"not a pdf at all, just garbage bytes")

    assert result.status == ExtractionStatus.FAILED
    assert result.extracted_text is None


def test_image_only_pdf_is_skipped() -> None:
    result = extract_pdf_text(make_blank_image_only_pdf())

    assert result.status == ExtractionStatus.SKIPPED
    assert result.extracted_text is None


def test_discovers_same_domain_pdf_links_only() -> None:
    html = """
    <a href="/docs/report.pdf">Report</a>
    <a href="https://other-domain.test/external.pdf">External</a>
    <a href="/page.html">Not a PDF</a>
    """

    discovered = discover_linked_documents(html, base_url="https://example.com/articles/")

    urls = [d.url for d in discovered]
    assert urls == ["https://example.com/docs/report.pdf"]


def test_discovers_deduplicates_repeated_links() -> None:
    html = '<a href="/a.pdf">A</a><a href="/a.pdf">Same again</a>'

    discovered = discover_linked_documents(html, base_url="https://example.com/")

    assert len(discovered) == 1
