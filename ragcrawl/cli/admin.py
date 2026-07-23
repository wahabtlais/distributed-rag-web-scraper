"""Operator admin commands (IMPLEMENTATION_PLAN.md Task 1.5)."""

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import bootstrap_schema, build_engine


def bootstrap() -> None:
    """Enable required Postgres extensions and create the schema. Idempotent."""
    settings = get_settings()
    engine = build_engine(settings)
    bootstrap_schema(engine)
    print("Schema bootstrap complete.")
