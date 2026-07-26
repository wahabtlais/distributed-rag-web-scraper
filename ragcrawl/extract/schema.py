"""``ExtractedPage`` — the one validation gate between extraction and
persistence (IMPLEMENTATION_PLAN.md Task 3.5, ARCHITECTURE.md §12.3).

Using Pydantic here — the same library FastAPI already uses for the API
layer — means one validation system, one mental model, across the whole
codebase.
"""

from datetime import date
from typing import Any

from pydantic import BaseModel, Field, HttpUrl, ValidationError, field_validator

_MAX_CLEAN_TEXT_CHARS = 2_000_000
_MAX_TITLE_CHARS = 1000
_MAX_LINKS = 10_000


class HeadingEntry(BaseModel):
    level: int = Field(ge=1, le=6)
    text: str


class TableEntry(BaseModel):
    markdown_parts: list[str]


class ListEntry(BaseModel):
    ordered: bool
    items: list[str]


class CodeBlockEntry(BaseModel):
    text: str
    language: str | None = None


class DocumentEntry(BaseModel):
    url: str
    extracted_text: str | None = None
    page_count: int | None = None
    status: str


class ExtractedPage(BaseModel):
    url: str
    title: str | None = Field(default=None, max_length=_MAX_TITLE_CHARS)
    clean_text: str = Field(min_length=1, max_length=_MAX_CLEAN_TEXT_CHARS)
    headings: list[HeadingEntry] = Field(default_factory=list)
    tables: list[TableEntry] = Field(default_factory=list)
    lists: list[ListEntry] = Field(default_factory=list)
    code_blocks: list[CodeBlockEntry] = Field(default_factory=list)
    documents: list[DocumentEntry] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    language: str = Field(min_length=2, max_length=8)
    word_count: int = Field(ge=0)
    links: list[str] = Field(default_factory=list, max_length=_MAX_LINKS)
    publish_date: date | None = None  # pydantic parses/rejects ISO-8601 natively

    @field_validator("url")
    @classmethod
    def _url_must_be_valid_http(cls, value: str) -> str:
        HttpUrl(value)  # raises pydantic's own ValidationError if malformed
        return value

    @field_validator("language")
    @classmethod
    def _language_must_look_like_a_tag(cls, value: str) -> str:
        if not value.replace("-", "").isalpha():
            raise ValueError(f"language code {value!r} doesn't look like a language tag")
        return value

    @field_validator("clean_text")
    @classmethod
    def _clean_text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("clean_text must not be blank")
        return value


class ExtractedPageValidationError(Exception):
    """Raised when a payload fails ``ExtractedPage`` validation. Carries
    the offending payload so a caller (``process_page``) can dead-letter
    it usefully instead of just logging "validation failed"."""

    def __init__(self, message: str, payload: dict[str, Any]) -> None:
        super().__init__(message)
        self.payload = payload


def validate_extracted_page(payload: dict[str, Any]) -> ExtractedPage:
    """The one gate: no path may persist extracted content without going
    through this."""
    try:
        return ExtractedPage.model_validate(payload)
    except ValidationError as exc:
        raise ExtractedPageValidationError(str(exc), payload) from exc
