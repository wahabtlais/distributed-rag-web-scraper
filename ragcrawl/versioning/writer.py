"""Append-only version writer with atomic activation swap
(IMPLEMENTATION_PLAN.md Task 4.3, ARCHITECTURE.md §12.4, Rule 24).

The correctness core of the versioning feature: **exactly one active
version per page, always**. A ``SELECT ... FOR UPDATE`` row lock on the
owning ``Page`` serializes concurrent writers for the same page — the
loser blocks until the winner commits, then re-reads the now-current
version and correctly no-ops instead of racing to create a second "v2".
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ragcrawl.core.models import Page, PageVersion
from ragcrawl.versioning.diffing import compute_change_ratio, compute_diff


@dataclass(frozen=True)
class VersionWriteResult:
    created: bool
    version: PageVersion
    version_no: int


def write_version(
    session: Session,
    page_id: uuid.UUID,
    *,
    raw_hash: str,
    clean_hash: str,
    raw_html: str | None,
    title: str | None,
    clean_text: str,
    structured_data: dict[str, Any] | None,
    word_count: int | None,
    language: str | None,
) -> VersionWriteResult:
    """Creates a new ``page_versions`` row and atomically activates it,
    or no-ops (returns the existing active version) if ``clean_hash``
    matches it exactly.

    Must run inside a transaction the caller controls — the row lock
    only serializes concurrent callers while *that* transaction stays
    open; it commits nothing itself.
    """
    page = session.execute(select(Page).where(Page.id == page_id).with_for_update()).scalar_one()

    current_version = (
        session.get(PageVersion, page.current_version_id)
        if page.current_version_id is not None
        else None
    )

    if current_version is not None and current_version.clean_hash == clean_hash:
        return VersionWriteResult(
            created=False, version=current_version, version_no=current_version.version_no
        )

    next_version_no = current_version.version_no + 1 if current_version is not None else 1
    previous_text = current_version.clean_text if current_version is not None else None

    new_version = PageVersion(
        id=uuid.uuid4(),
        page_id=page_id,
        version_no=next_version_no,
        raw_hash=raw_hash,
        clean_hash=clean_hash,
        raw_html=raw_html,
        title=title,
        clean_text=clean_text,
        structured_data=structured_data,
        word_count=word_count,
        language=language,
        diff_from_previous=compute_diff(previous_text, clean_text),
        change_ratio=compute_change_ratio(previous_text, clean_text),
        is_active=True,
    )
    session.add(new_version)
    session.flush()  # resolves new_version.id before pages.current_version_id points at it

    if current_version is not None:
        current_version.is_active = False

    page.current_version_id = new_version.id
    page.last_changed_at = datetime.now(UTC)

    return VersionWriteResult(created=True, version=new_version, version_no=next_version_no)
