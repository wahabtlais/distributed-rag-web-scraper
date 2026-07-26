"""Integration tests for ragcrawl.core.db.bootstrap_schema (IMPLEMENTATION_PLAN.md Task 1.5).

Requires a reachable Postgres with pgvector (see docs/RUNBOOK.md).
"""

import pytest
from sqlalchemy import inspect

from ragcrawl.core.config import Settings
from ragcrawl.core.db import bootstrap_schema, build_engine
from ragcrawl.core.models import Base

pytestmark = pytest.mark.integration


def test_bootstrap_is_idempotent_and_creates_vector_and_fts_indexes(settings: Settings) -> None:
    # Deliberately does not drop_all in teardown: this opens its own throwaway
    # Engine, but bootstrap_schema/drop_all are DDL against the real, shared
    # Postgres database, not scoped to this Engine object — dropping it here
    # would wipe the schema every other test in the session relies on
    # (tests/conftest.py's _session_engine bootstraps once and never
    # recreates it). Confirmed directly: this drop_all wiped crawl_jobs and
    # every other table for every test that ran afterward in a full-suite run.
    engine = build_engine(settings)
    try:
        bootstrap_schema(engine)
        bootstrap_schema(engine)  # second run must be a no-op, not an error

        inspector = inspect(engine)
        assert set(Base.metadata.tables) <= set(inspector.get_table_names())

        chunk_indexes = {ix["name"] for ix in inspector.get_indexes("chunks")}
        assert "ix_chunks_embedding_hnsw" in chunk_indexes
        assert "ix_chunks_tsv_gin" in chunk_indexes
    finally:
        engine.dispose()
