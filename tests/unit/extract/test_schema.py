"""Tests for ragcrawl.extract.schema (IMPLEMENTATION_PLAN.md Task 3.5)."""

import pytest

from ragcrawl.extract.schema import ExtractedPageValidationError, validate_extracted_page

pytestmark = pytest.mark.unit


def _valid_payload(**overrides: object) -> dict:
    payload = {
        "url": "https://example.com/page",
        "title": "A Page",
        "clean_text": "Some real content here.",
        "headings": [{"level": 1, "text": "A Page"}],
        "language": "en",
        "word_count": 4,
        "links": ["https://example.com/other"],
        "publish_date": "2026-01-15",
    }
    payload.update(overrides)
    return payload


def test_valid_payload_passes() -> None:
    page = validate_extracted_page(_valid_payload())

    assert page.url == "https://example.com/page"
    assert page.word_count == 4
    assert page.publish_date.isoformat() == "2026-01-15"


def test_invalid_url_is_rejected() -> None:
    with pytest.raises(ExtractedPageValidationError):
        validate_extracted_page(_valid_payload(url="not a url at all"))


def test_non_iso8601_publish_date_is_rejected() -> None:
    with pytest.raises(ExtractedPageValidationError):
        validate_extracted_page(_valid_payload(publish_date="15th of January"))


def test_invalid_language_code_is_rejected() -> None:
    with pytest.raises(ExtractedPageValidationError):
        validate_extracted_page(_valid_payload(language="not_a_lang_code_123"))


def test_oversized_title_is_rejected() -> None:
    with pytest.raises(ExtractedPageValidationError):
        validate_extracted_page(_valid_payload(title="x" * 2000))


def test_blank_clean_text_is_rejected() -> None:
    with pytest.raises(ExtractedPageValidationError):
        validate_extracted_page(_valid_payload(clean_text="   "))


def test_missing_clean_text_is_rejected() -> None:
    payload = _valid_payload()
    del payload["clean_text"]
    with pytest.raises(ExtractedPageValidationError):
        validate_extracted_page(payload)


def test_validation_error_carries_the_offending_payload() -> None:
    bad_payload = _valid_payload(url="not a url")

    with pytest.raises(ExtractedPageValidationError) as exc_info:
        validate_extracted_page(bad_payload)

    assert exc_info.value.payload == bad_payload
