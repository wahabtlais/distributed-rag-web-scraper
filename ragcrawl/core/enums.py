"""Shared status/state enums (IMPLEMENTATION_PLAN.md Task 1.4).

Every enumerated field in ``ARCHITECTURE.md` §8 is a Python ``Enum`` here,
never an inline string literal in ``models.py``. Values that are not spelled
out verbatim in the architecture are recorded, with rationale, in
``docs/DECISIONS.md``.
"""

from enum import StrEnum


class RenderPolicy(StrEnum):
    """``domains.render_policy`` / ``crawl_jobs.render_policy`` (ARCHITECTURE.md §8)."""

    NEVER = "never"
    AUTO = "auto"
    ALWAYS = "always"


class BreakerState(StrEnum):
    """``domains.breaker_state`` — circuit breaker states (ARCHITECTURE.md §11.8)."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CrawlJobStatus(StrEnum):
    """``crawl_jobs.status`` (ARCHITECTURE.md §8).

    ``CANCELLED`` is not one of the five values §8 names — added for Task
    2.15's `POST /crawl/{id}/cancel`, which ARCHITECTURE.md §14 requires
    ("Job control") without specifying the resulting status value. See
    docs/DECISIONS.md.
    """

    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PageState(StrEnum):
    """``pages.state`` — lifecycle of a single URL.

    Only ``GONE`` is spelled out verbatim in ``ARCHITECTURE.md`` §11.7
    ("Mark page `gone`" for permanent client errors). The remaining values
    are this implementation's read of the task-chaining lifecycle in §10.3
    and are recorded as a decision in ``docs/DECISIONS.md``.
    """

    DISCOVERED = "discovered"
    QUEUED = "queued"
    CRAWLING = "crawling"
    ACTIVE = "active"
    UNCHANGED = "unchanged"
    GONE = "gone"
    FAILED = "failed"


class DocType(StrEnum):
    """``documents.doc_type`` (ARCHITECTURE.md §8)."""

    PDF = "pdf"
    CSV = "csv"
    TXT = "txt"


class ExtractionStatus(StrEnum):
    """``documents.extraction_status``.

    ``ARCHITECTURE.md`` §12.2 only names the requirement ("encrypted or
    image-only PDFs recorded with `extraction_status` and skipped"); this
    set of values is this implementation's read and is recorded as a
    decision in ``docs/DECISIONS.md``.
    """

    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class ChunkContentType(StrEnum):
    """``chunks.content_type`` (ARCHITECTURE.md §8, §12.2)."""

    PROSE = "prose"
    TABLE = "table"
    LIST = "list"
    CODE = "code"
    DOCUMENT = "document"


class ErrorType(StrEnum):
    """``dead_letters.error_type`` — failure classes (ARCHITECTURE.md §11.7)."""

    TRANSIENT_NETWORK = "transient_network"
    SERVER_TRANSIENT = "server_transient"
    THROTTLING = "throttling"
    IP_BLOCK = "ip_block"
    PERMANENT_CLIENT = "permanent_client"
    PARSE_FAILURE = "parse_failure"
    WORKER_CRASH = "worker_crash"


class DeadLetterStatus(StrEnum):
    """``dead_letters.status`` (ARCHITECTURE.md §8)."""

    OPEN = "open"
    REQUEUED = "requeued"
    RESOLVED = "resolved"
    IGNORED = "ignored"


class AdmissionOutcome(StrEnum):
    """Outcome of ``ragcrawl.frontier.admission.admit()`` (IMPLEMENTATION_PLAN.md
    Task 2.6).

    ``INVALID_URL`` is not one of the five outcomes IMPLEMENTATION_PLAN.md
    names — added because ``canonicalize()`` can raise on a malformed URL,
    and ``admit()`` is meant to be the *one* place every URL passes
    through, never letting an exception escape in place of a typed
    outcome. See docs/DECISIONS.md.
    """

    ADMITTED = "admitted"
    DUPLICATE = "duplicate"
    ROBOTS_DENIED = "robots_denied"
    BREAKER_OPEN = "breaker_open"
    RATE_LIMITED = "rate_limited"
    INVALID_URL = "invalid_url"
