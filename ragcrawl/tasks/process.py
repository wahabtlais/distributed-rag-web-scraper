"""``process_page`` — thin orchestration of the extraction pipeline
(IMPLEMENTATION_PLAN.md Task 3.7, ARCHITECTURE.md §12).

Consumes what ``fetch_page``/``render_page`` enqueue: ``{page_id, job_id,
url, raw_html, raw_hash}``. Runs boilerplate/table/metadata/document
extraction, validates the result through ``ExtractedPage`` (the one gate —
Task 3.5), enqueues newly-discovered links (reusing
``ragcrawl.tasks.fetch.admit_and_enqueue``, the same admit-then-create-
then-enqueue path seeds go through), and hands off to embedding.

Versioning uses Task 4.3's real version writer: a new ``page_versions``
row only when ``clean_hash`` differs from the current active version
(Tier 3 of Task 4.2's change detection) — a cosmetic-only change skips
both the new version *and* re-embedding, since the indexed content is
already correct.
"""

import uuid
from functools import lru_cache

from selectolax.parser import HTMLParser
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import CrawlJobStatus, ExtractionStatus, PageState
from ragcrawl.core.hashing import clean_hash as compute_clean_hash
from ragcrawl.core.models import CrawlJob, Page
from ragcrawl.extract.boilerplate import extract_main_content
from ragcrawl.extract.documents import (
    DiscoveredDocument,
    discover_linked_documents,
    extract_pdf_text,
)
from ragcrawl.extract.links import LinkDiscoveryConfig, discover_links
from ragcrawl.extract.metadata import extract_metadata
from ragcrawl.extract.schema import ExtractedPage, validate_extracted_page
from ragcrawl.extract.tables import extract_tables
from ragcrawl.fetcher.http import fetch as http_fetch
from ragcrawl.frontier.admission import increment_counter
from ragcrawl.tasks.app import app
from ragcrawl.tasks.dlq import DeadLetterTask
from ragcrawl.versioning.scheduling import compute_next_recrawl
from ragcrawl.versioning.writer import write_version

_HALTED_JOB_STATUSES = (CrawlJobStatus.PAUSED, CrawlJobStatus.CANCELLED)


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return build_session_factory(build_engine(get_settings()))


@app.task(  # type: ignore[untyped-decorator]
    bind=True, base=DeadLetterTask, name="ragcrawl.tasks.process.process_page"
)
def process_page(
    self: DeadLetterTask, page_id: str, job_id: str, url: str, raw_html: str, raw_hash: str
) -> None:
    if _job_should_halt(job_id):
        return
    validated = _extract_and_validate(url, raw_html)
    changed = _write_version(page_id, job_id, raw_hash, raw_html, validated)
    _enqueue_discovered_links(page_id, job_id, url, raw_html)
    if changed:
        _enqueue_embed(page_id, job_id, url, validated)


def _job_should_halt(job_id: str) -> bool:
    with _session_factory()() as session:
        job = session.get(CrawlJob, uuid.UUID(job_id))
    return job is not None and job.status in _HALTED_JOB_STATUSES


def _extract_and_validate(url: str, raw_html: str) -> ExtractedPage:
    boilerplate = extract_main_content(raw_html)
    metadata = extract_metadata(raw_html, fallback_text=boilerplate.text)
    tables = extract_tables(raw_html)
    documents = _extract_linked_documents(url, raw_html)
    # Informational only (e.g. a future GET /pages/{id} "outbound links"
    # view) — unfiltered and undepthed, unlike _enqueue_discovered_links'
    # own admission-bound call below.
    all_links = discover_links(
        raw_html, page_url=url, current_depth=0, config=LinkDiscoveryConfig(same_domain_only=False)
    )

    payload = {
        "url": url,
        "title": _extract_title(raw_html),
        "clean_text": boilerplate.text,
        "headings": [{"level": h.level, "text": h.text} for h in boilerplate.headings],
        "tables": [{"markdown_parts": parts} for parts in tables],
        "lists": [{"ordered": lst.ordered, "items": lst.items} for lst in metadata.lists],
        "code_blocks": [
            {"text": block.text, "language": block.language} for block in metadata.code_blocks
        ],
        "documents": documents,
        "metadata": {
            "open_graph": metadata.open_graph,
            "json_ld": metadata.json_ld,
            "meta_tags": metadata.meta_tags,
        },
        "language": metadata.language,
        "word_count": len(boilerplate.text.split()),
        "links": all_links,
        "publish_date": metadata.publish_date,
    }
    return validate_extracted_page(payload)


def _extract_title(raw_html: str) -> str | None:
    node = HTMLParser(raw_html).css_first("title")
    return node.text(strip=True) if node is not None else None


def _extract_linked_documents(url: str, raw_html: str) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for doc in discover_linked_documents(raw_html, url):
        entries.append(_fetch_and_extract_document(doc))
    return entries


def _fetch_and_extract_document(doc: DiscoveredDocument) -> dict[str, object]:
    try:
        fetched = http_fetch(doc.url)
        result = extract_pdf_text(fetched.body)
    except Exception:
        return {
            "url": doc.url,
            "extracted_text": None,
            "page_count": None,
            "status": ExtractionStatus.FAILED.value,
        }
    return {
        "url": doc.url,
        "extracted_text": result.extracted_text,
        "page_count": result.page_count,
        "status": result.status.value,
    }


_STRUCTURED_DATA_FIELDS = (
    "headings",
    "tables",
    "lists",
    "code_blocks",
    "metadata",
    "links",
    "publish_date",
)


def _build_structured_data(validated: ExtractedPage) -> dict[str, object]:
    """Everything ARCHITECTURE.md §8 names for ``structured_data``
    ("headings tree, tables, metadata, links") that doesn't already have
    its own ``page_versions`` column — durable enough that Task 5.7's
    reindex can rebuild a full ``ExtractedPage`` from a stored version
    alone, with no recrawl needed."""
    full = validated.model_dump(mode="json")
    return {key: full[key] for key in _STRUCTURED_DATA_FIELDS}


def _write_version(
    page_id: str, job_id: str, raw_hash: str, raw_html: str, validated: ExtractedPage
) -> bool:
    """Tier 3 of change detection lives inside ``write_version`` itself
    (it no-ops when ``clean_hash`` matches the current active version).
    Returns whether this crawl actually changed the page — the caller
    uses that to skip re-embedding identical content."""
    structured_data = _build_structured_data(validated)
    new_clean_hash = compute_clean_hash(validated.clean_text, structured_data)
    with _session_factory()() as session:
        result = write_version(
            session,
            uuid.UUID(page_id),
            raw_hash=raw_hash,
            clean_hash=new_clean_hash,
            raw_html=raw_html,
            title=validated.title,
            clean_text=validated.clean_text,
            structured_data=structured_data,
            word_count=validated.word_count,
            language=validated.language,
        )
        session.execute(
            update(Page).where(Page.id == uuid.UUID(page_id)).values(state=PageState.ACTIVE)
        )
        session.commit()

    _apply_recrawl_schedule(page_id, changed=result.created)
    increment_counter(uuid.UUID(job_id), "changed" if result.created else "unchanged")
    return result.created


def _apply_recrawl_schedule(page_id: str, *, changed: bool) -> None:
    with _session_factory()() as session:
        page = session.get(Page, uuid.UUID(page_id))
        current_interval = page.crawl_interval_seconds if page is not None else None
    schedule = compute_next_recrawl(changed=changed, current_interval_seconds=current_interval)
    with _session_factory()() as session:
        session.execute(
            update(Page)
            .where(Page.id == uuid.UUID(page_id))
            .values(
                next_crawl_at=schedule.next_crawl_at,
                crawl_interval_seconds=schedule.crawl_interval_seconds,
            )
        )
        session.commit()


def _enqueue_discovered_links(page_id: str, job_id: str, url: str, raw_html: str) -> None:
    with _session_factory()() as session:
        page = session.get(Page, uuid.UUID(page_id))
        job = session.get(CrawlJob, uuid.UUID(job_id))
        if page is None or job is None:
            return
        # ARCHITECTURE.md §16 ("Resource exhaustion") names "max pages per
        # job" as a mitigation — this is the one place that bound is
        # actually enforced: newly-discovered links stop being admitted
        # once the job's page count reaches its cap. Explicit seed URLs
        # (admit_seed_urls) are exempt on purpose — a user's own seed list
        # is a request, not runaway discovery.
        if job.max_pages is not None:
            page_count = session.execute(
                select(func.count()).select_from(Page).where(Page.job_id == job.id)
            ).scalar_one()
            if page_count >= job.max_pages:
                return

    config = LinkDiscoveryConfig(
        allow_patterns=job.allow_patterns, deny_patterns=job.deny_patterns, max_depth=job.max_depth
    )
    links = discover_links(raw_html, page_url=url, current_depth=page.depth, config=config)
    for link in links:
        _admit_and_enqueue_link(job_id, link, depth=page.depth + 1, discovered_from_page_id=page_id)


def _admit_and_enqueue_link(
    job_id: str, link: str, *, depth: int, discovered_from_page_id: str
) -> None:
    # Imported lazily, not at module level: ragcrawl.tasks.fetch imports
    # ragcrawl.tasks.app, whose own bottom-of-file registration block
    # imports this module — a top-level import here would be a genuine
    # circular import whenever something imports tasks.fetch *before*
    # tasks.process has already finished loading (e.g. ragcrawl.api.routers.crawl).
    from ragcrawl.tasks.fetch import admit_and_enqueue, retry_admission_if_gated

    result = admit_and_enqueue(
        job_id, link, depth=depth, discovered_from_page_id=discovered_from_page_id
    )
    retry_admission_if_gated(
        job_id, link, result, depth=depth, discovered_from_page_id=discovered_from_page_id
    )


def _enqueue_embed(page_id: str, job_id: str, url: str, validated: ExtractedPage) -> None:
    # Same interim hand-off pattern as fetch_page/render_page: no durable
    # sink exists for extracted content until Phase 4/5 land.
    _enqueue_next_stage(
        "ragcrawl.tasks.index.index_version",
        {
            "page_id": page_id,
            "job_id": job_id,
            "url": url,
            "extracted_page": validated.model_dump(mode="json"),
        },
    )


def _enqueue_next_stage(task_name: str, kwargs: dict[str, object]) -> None:
    app.send_task(task_name, kwargs=kwargs)
