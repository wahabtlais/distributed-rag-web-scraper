"""Typed application configuration (IMPLEMENTATION_PLAN.md Task 1.1).

``Settings`` is the single source of configuration truth (Rule 21): every
tunable named in ``ARCHITECTURE.md`` is a typed field here, loaded from
environment variables (and, for local development, a ``.env`` file). No
other module in the repository may call ``os.getenv`` directly.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Role = Literal[
    "api",
    "scheduler",
    "fetch-worker",
    "render-worker",
    "process-worker",
    "embed-worker",
]
LlmProvider = Literal["anthropic", "openai", "ollama"]
LogFormat = Literal["console", "json"]


class Settings(BaseSettings):
    """Application-wide configuration, sourced from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Container role selection (ARCHITECTURE.md §3.2/§5) ---
    role: Role = "api"

    # --- Database (ARCHITECTURE.md §7.3) ---
    database_url: str = "postgresql+psycopg://ragcrawl:postgres@localhost:5432/ragcrawl"
    db_pool_size: int = 10
    db_max_overflow: int = 10

    # --- Redis (ARCHITECTURE.md §7.6) ---
    redis_url: str = "redis://localhost:6379/0"

    # --- Worker concurrency (ARCHITECTURE.md §10.5) ---
    worker_concurrency: int = 4

    # --- Logging (ARCHITECTURE.md §7.17) ---
    log_level: str = "INFO"
    log_format: LogFormat = "console"

    # --- API auth (ARCHITECTURE.md §14) ---
    api_key: str
    api_rate_limit_rps: float = 10.0

    # --- Crawling identity & politeness (ARCHITECTURE.md §11.3, §19.1) ---
    user_agent: str = "ragcrawl-bot/0.1"
    contact_url: str = "https://example.com/about-this-crawler"
    default_rate_limit_rps: float = 1.0
    default_rate_limit_burst: int = 2

    # --- Fetch limits (ARCHITECTURE.md §11.4) ---
    fetch_connect_timeout_s: float = 10.0
    fetch_read_timeout_s: float = 30.0
    fetch_total_timeout_s: float = 60.0
    fetch_max_redirects: int = 5
    fetch_max_body_bytes: int = 10_485_760

    # --- Render worker (ARCHITECTURE.md §5.4, §10.1) ---
    render_timeout_s: float = 30.0

    # --- Chunking (ARCHITECTURE.md §13.1) ---
    chunk_target_tokens: int = 512
    chunk_max_tokens: int = 768
    chunk_overlap_tokens: int = 75

    # --- Embeddings & reranker (ARCHITECTURE.md §7.11) ---
    embedding_model_name: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    reranker_model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    reranker_enabled: bool = True

    # --- Retrieval (ARCHITECTURE.md §13.2) ---
    retrieval_vector_k: int = 30
    retrieval_keyword_k: int = 30
    retrieval_rrf_k: int = 60
    diversity_max_per_domain: int = 3
    diversity_max_per_page: int = 2
    context_token_budget: int = 3000

    # --- LLM provider adapter (ARCHITECTURE.md §7.12, §13.3) ---
    llm_provider: LlmProvider = "anthropic"
    llm_fallback_provider: LlmProvider = "ollama"
    llm_model: str = ""
    llm_temperature: float = 0.1
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"


@lru_cache
def get_settings() -> Settings:
    """Cached singleton accessor. Call this instead of constructing ``Settings()``.

    ``api_key`` has no default because it must come from the environment, so
    static analysis can't see that ``pydantic-settings`` supplies it at
    runtime — hence the narrow, necessary ignore below.
    """
    return Settings()  # type: ignore[call-arg]
