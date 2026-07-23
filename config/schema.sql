-- config/schema.sql — REFERENCE ONLY.
--
-- This file documents the schema produced by ragcrawl.core.db.bootstrap_schema()
-- and ragcrawl.core.models (IMPLEMENTATION_PLAN.md Task 1.4/1.5). It is not
-- executed by any code path — the ORM models are the single source of truth
-- for the live schema, created via SQLAlchemy's Base.metadata.create_all().
-- Alembic is deliberately not used (ARCHITECTURE.md §7.18); bootstrap_schema()
-- is the idempotent creation mechanism instead. Keep this file in sync with
-- ragcrawl/core/models.py when either changes.

-- ---------------------------------------------------------------------------
-- Extensions
-- ---------------------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------------
-- Enums
-- ---------------------------------------------------------------------------
CREATE TYPE render_policy AS ENUM ('never', 'auto', 'always');
CREATE TYPE breaker_state AS ENUM ('closed', 'open', 'half_open');
CREATE TYPE crawl_job_status AS ENUM ('queued', 'running', 'paused', 'completed', 'failed');
CREATE TYPE page_state AS ENUM
    ('discovered', 'queued', 'crawling', 'active', 'unchanged', 'gone', 'failed');
CREATE TYPE doc_type AS ENUM ('pdf', 'csv', 'txt');
CREATE TYPE extraction_status AS ENUM ('pending', 'success', 'failed', 'skipped');
CREATE TYPE chunk_content_type AS ENUM ('prose', 'table', 'list', 'code', 'document');
CREATE TYPE error_type AS ENUM
    ('transient_network', 'server_transient', 'throttling', 'ip_block',
     'permanent_client', 'parse_failure', 'worker_crash');
CREATE TYPE dead_letter_status AS ENUM ('open', 'requeued', 'resolved', 'ignored');

-- ---------------------------------------------------------------------------
-- domains — keyed by host (natural key); see docs/DECISIONS.md
-- ---------------------------------------------------------------------------
CREATE TABLE domains (
    host                  TEXT PRIMARY KEY,
    robots_txt            TEXT,
    robots_fetched_at     TIMESTAMPTZ,
    crawl_delay_seconds   DOUBLE PRECISION,
    max_rps               DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    max_concurrency       INTEGER NOT NULL DEFAULT 2,
    render_policy         render_policy NOT NULL DEFAULT 'auto',
    user_agent            TEXT,
    is_blocked            BOOLEAN NOT NULL DEFAULT FALSE,
    breaker_state         breaker_state NOT NULL DEFAULT 'closed',
    breaker_opened_at     TIMESTAMPTZ,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    tos_reviewed_at       TIMESTAMPTZ,
    tos_notes             TEXT
);

-- ---------------------------------------------------------------------------
-- crawl_jobs
-- ---------------------------------------------------------------------------
CREATE TABLE crawl_jobs (
    id              UUID PRIMARY KEY,
    name            TEXT NOT NULL,
    seed_urls       TEXT[] NOT NULL,
    allow_patterns  TEXT[],
    deny_patterns   TEXT[],
    max_depth       INTEGER,
    max_pages       INTEGER,
    render_policy   render_policy NOT NULL DEFAULT 'auto',
    status          crawl_job_status NOT NULL DEFAULT 'queued',
    discovered      INTEGER NOT NULL DEFAULT 0,
    fetched         INTEGER NOT NULL DEFAULT 0,
    skipped_robots  INTEGER NOT NULL DEFAULT 0,
    unchanged       INTEGER NOT NULL DEFAULT 0,
    changed         INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    dead_lettered   INTEGER NOT NULL DEFAULT 0,
    started_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ
);

-- ---------------------------------------------------------------------------
-- pages — identity of a URL; mutable crawl state, no content
-- ---------------------------------------------------------------------------
CREATE TABLE pages (
    id                        UUID PRIMARY KEY,
    job_id                    UUID NOT NULL REFERENCES crawl_jobs (id),
    domain_id                 TEXT NOT NULL REFERENCES domains (host),
    url                       TEXT NOT NULL,
    canonical_url             TEXT NOT NULL,
    url_hash                  TEXT NOT NULL,
    depth                     INTEGER NOT NULL DEFAULT 0,
    discovered_from_page_id   UUID REFERENCES pages (id),
    first_crawled_at          TIMESTAMPTZ,
    last_crawled_at           TIMESTAMPTZ,
    last_changed_at           TIMESTAMPTZ,
    next_crawl_at             TIMESTAMPTZ,
    crawl_interval_seconds    INTEGER,
    etag                      TEXT,
    last_modified             TEXT,
    http_status               INTEGER,
    content_type              TEXT,
    current_version_id        UUID,  -- FK to page_versions.id added via ALTER (circular)
    state                     page_state NOT NULL DEFAULT 'discovered',
    consecutive_failures      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (job_id, url_hash)
);
CREATE INDEX ix_pages_next_crawl_at ON pages (next_crawl_at);

-- ---------------------------------------------------------------------------
-- page_versions — append-only, never updated
-- ---------------------------------------------------------------------------
CREATE TABLE page_versions (
    id                   UUID PRIMARY KEY,
    page_id              UUID NOT NULL REFERENCES pages (id),
    version_no           INTEGER NOT NULL,
    raw_hash             TEXT NOT NULL,
    clean_hash           TEXT NOT NULL,
    raw_html             TEXT,
    title                TEXT,
    clean_text           TEXT,
    structured_data      JSONB,
    word_count           INTEGER,
    language             TEXT,
    diff_from_previous   TEXT,
    change_ratio         DOUBLE PRECISION,
    fetched_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (page_id, version_no)
);

ALTER TABLE pages
    ADD CONSTRAINT fk_pages_current_version_id
    FOREIGN KEY (current_version_id) REFERENCES page_versions (id);

-- ---------------------------------------------------------------------------
-- documents — non-HTML artifacts discovered on a page
-- ---------------------------------------------------------------------------
CREATE TABLE documents (
    id                  UUID PRIMARY KEY,
    page_version_id     UUID NOT NULL REFERENCES page_versions (id),
    url                 TEXT NOT NULL,
    doc_type            doc_type NOT NULL,
    content_hash        TEXT NOT NULL,
    extracted_text      TEXT,
    page_count          INTEGER,
    extraction_status   extraction_status NOT NULL DEFAULT 'pending'
);

-- ---------------------------------------------------------------------------
-- chunks — the retrieval unit
-- ---------------------------------------------------------------------------
CREATE TABLE chunks (
    id                 UUID PRIMARY KEY,
    page_version_id    UUID NOT NULL REFERENCES page_versions (id),
    page_id            UUID NOT NULL REFERENCES pages (id),  -- denormalized for fast filtering
    chunk_index        INTEGER NOT NULL,
    chunk_hash         TEXT NOT NULL,
    content_type       chunk_content_type NOT NULL,
    text               TEXT NOT NULL,
    token_count        INTEGER NOT NULL,
    heading_path       TEXT,
    char_start         INTEGER,
    char_end           INTEGER,
    embedding          VECTOR(384),
    tsv                TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    is_active          BOOLEAN NOT NULL DEFAULT TRUE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (page_version_id, chunk_index)
);
CREATE INDEX ix_chunks_page_id_is_active ON chunks (page_id, is_active);
CREATE INDEX ix_chunks_embedding_hnsw ON chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX ix_chunks_tsv_gin ON chunks USING gin (tsv);

-- ---------------------------------------------------------------------------
-- dead_letters
-- ---------------------------------------------------------------------------
CREATE TABLE dead_letters (
    id                 UUID PRIMARY KEY,
    task_name          TEXT NOT NULL,
    payload            JSONB NOT NULL,
    url                TEXT,
    domain_id          TEXT REFERENCES domains (host),
    job_id             UUID REFERENCES crawl_jobs (id),
    error_type         error_type NOT NULL,
    error_message      TEXT NOT NULL,
    traceback          TEXT,
    attempts           INTEGER NOT NULL DEFAULT 0,
    first_failed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_failed_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    status             dead_letter_status NOT NULL DEFAULT 'open',
    resolved_at        TIMESTAMPTZ
);
CREATE INDEX ix_dead_letters_status_error_type ON dead_letters (status, error_type);

-- ---------------------------------------------------------------------------
-- qa_traces
-- ---------------------------------------------------------------------------
CREATE TABLE qa_traces (
    id                    UUID PRIMARY KEY,
    query                 TEXT NOT NULL,
    retrieved_chunk_ids   UUID[],
    rerank_scores         DOUBLE PRECISION[],
    used_chunk_ids        UUID[],
    answer                TEXT,
    citations             JSONB,
    model                 TEXT,
    latency_ms            INTEGER,
    token_counts          JSONB,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- eval_runs
-- ---------------------------------------------------------------------------
CREATE TABLE eval_runs (
    id                   UUID PRIMARY KEY,
    run_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    golden_set_version   TEXT NOT NULL,
    recall_at_5          DOUBLE PRECISION,
    mrr                  DOUBLE PRECISION,
    hit_rate             DOUBLE PRECISION,
    mean_latency_ms      DOUBLE PRECISION,
    config               JSONB
);
