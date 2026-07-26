"""``index_version`` — thin orchestration wrapper for the indexing pipeline
(IMPLEMENTATION_PLAN.md Task 5.6, ARCHITECTURE.md §13.1).

Consumes what ``process_page`` enqueues on ``q.embed``: ``{page_id, job_id,
url, extracted_page}`` — the same validated ``ExtractedPage`` payload,
re-validated here since a task boundary is a trust boundary.
"""

import uuid
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.extract.schema import ExtractedPage
from ragcrawl.indexing.pipeline import index_page_version
from ragcrawl.tasks.app import app
from ragcrawl.tasks.dlq import DeadLetterTask


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


@app.task(  # type: ignore[untyped-decorator]
    bind=True, base=DeadLetterTask, name="ragcrawl.tasks.index.index_version"
)
def index_version(
    self: DeadLetterTask, page_id: str, job_id: str, url: str, extracted_page: dict[str, Any]
) -> None:
    validated = ExtractedPage.model_validate(extracted_page)
    with _session_factory()() as session:
        index_page_version(session, uuid.UUID(page_id), validated)
        session.commit()
