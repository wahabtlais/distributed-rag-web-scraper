"""Tests for ragcrawl.core.config (IMPLEMENTATION_PLAN.md Task 1.1)."""

import pytest
from pydantic import ValidationError

from ragcrawl.core.config import Settings

pytestmark = pytest.mark.unit


def test_defaults_load_with_only_the_required_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "test-key")
    # This test asserts *default* values, so it must not depend on the
    # ambient shell/CI environment happening to leave these unset — a host
    # running integration tests with DATABASE_URL/REDIS_URL exported (the
    # documented 127.0.0.1 convention, docs/RUNBOOK.md) would otherwise
    # make this test fail for a reason that has nothing to do with a real
    # regression. Confirmed: this exact failure mode was hit repeatedly
    # this session and would also reproduce in CI (docs/DECISIONS.md).
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)

    settings = Settings(_env_file=None)

    assert settings.role == "api"
    assert settings.database_url.startswith("postgresql+psycopg://")
    assert settings.redis_url == "redis://127.0.0.1:6379/0"
    assert settings.embedding_model_name == "BAAI/bge-small-en-v1.5"
    assert settings.embedding_dim == 384
    assert settings.reranker_enabled is True
    assert settings.llm_provider == "anthropic"
    assert settings.llm_fallback_provider == "ollama"
    assert settings.anthropic_api_key == ""


def test_env_override_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("CHUNK_TARGET_TOKENS", "256")
    monkeypatch.setenv("ROLE", "fetch-worker")

    settings = Settings(_env_file=None)

    assert settings.log_level == "DEBUG"
    assert settings.chunk_target_tokens == 256
    assert settings.role == "fetch-worker"


def test_missing_required_secret_raises_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_KEY", raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "api_key" in str(exc_info.value)


def test_invalid_role_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.setenv("ROLE", "not-a-real-role")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_get_settings_is_a_cached_singleton(monkeypatch: pytest.MonkeyPatch) -> None:
    from ragcrawl.core.config import get_settings

    monkeypatch.setenv("API_KEY", "test-key")
    get_settings.cache_clear()

    first = get_settings()
    second = get_settings()

    assert first is second
    get_settings.cache_clear()
