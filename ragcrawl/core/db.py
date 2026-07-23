"""Database engine, session management, and schema bootstrap.

IMPLEMENTATION_PLAN.md Task 1.3 (engines, sessions, ping) and Task 1.5
(``bootstrap_schema`` — Alembic is deliberately not used, ARCHITECTURE.md
§7.18, so this idempotent function is the schema-creation mechanism).
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine, create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import Settings
from ragcrawl.core.models import Base

# pgvector's HNSW index and the tsvector GIN index depend on extensions that
# must exist before their column types (`vector`) or generated columns
# (`tsvector`) can be created, so they are created via explicit, idempotent
# DDL here rather than relying solely on ORM-declared indexes — which
# `create_all` only ever emits for tables it is creating for the first time,
# never retroactively for a table that already exists.
_EXTENSION_STATEMENTS = (
    "CREATE EXTENSION IF NOT EXISTS vector",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
)
_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw ON chunks "
    "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)",
    "CREATE INDEX IF NOT EXISTS ix_chunks_tsv_gin ON chunks USING gin (tsv)",
)


def build_engine(settings: Settings) -> Engine:
    """Build the sync engine used by Celery workers and the CLI."""
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )


def build_async_engine(settings: Settings) -> AsyncEngine:
    """Build the async engine used by the FastAPI process."""
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build the sync session factory used by Celery workers and the CLI."""
    return sessionmaker(bind=engine, expire_on_commit=False)


def build_async_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build the async session factory used by the FastAPI process."""
    return async_sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Yield a session, committing on success and rolling back on exception."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@asynccontextmanager
async def async_session_scope(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Async counterpart of ``session_scope``, for the API."""
    session = session_factory()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


def ping(engine: Engine) -> bool:
    """Synchronous health check — used by workers and the CLI."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def aping(engine: AsyncEngine) -> bool:
    """Async health check — used by the API's ``/ready`` endpoint."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def bootstrap_schema(engine: Engine) -> None:
    """Enable required extensions, create the schema, and create vector/FTS indexes.

    Idempotent: running this twice against the same database is a no-op.
    """
    with engine.begin() as conn:
        for statement in _EXTENSION_STATEMENTS:
            conn.execute(text(statement))

    Base.metadata.create_all(engine)

    with engine.begin() as conn:
        for statement in _INDEX_STATEMENTS:
            conn.execute(text(statement))
