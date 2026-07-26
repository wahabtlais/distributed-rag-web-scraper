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
    # `flower` is the monitoring role Task 1.12 added to entrypoint.sh and
    # docker-compose.yml but never to this Literal — a real crash-loop for
    # that container (Settings() rejects ROLE=flower at import time). Found
    # via Task 11.1's live demo; see docs/DECISIONS.md.
    "flower",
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
    # 127.0.0.1, not localhost: on Windows, localhost resolves to both ::1
    # and 127.0.0.1, and when the IPv6 attempt isn't answered (observed with
    # Docker Desktop's port-forwarding), every connection pays a multi-second
    # failed-then-fallback tax — measured directly at 130s vs 0.03s for a
    # single connection. This default only matters for host-side dev/test
    # use (production always sets a real DATABASE_URL/REDIS_URL from .env
    # pointing at the Compose service names); see docs/RUNBOOK.md.
    database_url: str = "postgresql+psycopg://ragcrawl:postgres@127.0.0.1:5432/ragcrawl"
    db_pool_size: int = 10
    db_max_overflow: int = 10

    # --- Redis (ARCHITECTURE.md §7.6) ---
    redis_url: str = "redis://127.0.0.1:6379/0"

    # --- Worker concurrency (ARCHITECTURE.md §10.5) ---
    worker_concurrency: int = 4

    # --- Logging (ARCHITECTURE.md §7.17) ---
    log_level: str = "INFO"
    log_format: LogFormat = "console"

    # --- API auth (ARCHITECTURE.md §14) ---
    api_key: str
    api_rate_limit_rps: float = 10.0
    # Expensive endpoints (/ask, /summarize) do real embed+rerank+LLM work
    # per request — a much lower budget than cheap reads/writes.
    api_rate_limit_rps_expensive: float = 1.0
    # Read-only endpoints (GET /pages, /search, /stats, ...) can be opened
    # up without a key for a public/demo deployment; mutating and expensive
    # endpoints always require one regardless of this setting.
    api_require_auth_for_reads: bool = True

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

    # --- Indexing (ARCHITECTURE.md §22 risk 3) ---
    # HNSW's build-time m/ef_construction are architecture-fixed (§8: m=16,
    # ef_construction=64) and not user-tunable; ef_search is the one
    # runtime-configurable knob, traded off between recall and latency.
    hnsw_ef_search: int = 40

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

    # --- RAG engine (ARCHITECTURE.md §13.3, Task 6.8) ---
    # ms-marco-MiniLM-L-6-v2 emits unbounded logits (observed: ~8.5 for a
    # clearly relevant pair, ~-11 for an irrelevant one) — 0.0 is a simple,
    # conservative "plausibly relevant at all" cutoff. Only applied when the
    # reranker actually ran; RRF scores live on an incomparable scale, so
    # there's nothing sound to threshold against once the reranker is down.
    rag_refusal_score_threshold: float = 0.0

    # --- LLM provider adapter (ARCHITECTURE.md §7.12, §13.3) ---
    llm_provider: LlmProvider = "anthropic"
    llm_fallback_provider: LlmProvider = "ollama"
    llm_model: str = ""
    llm_temperature: float = 0.1
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    # OpenRouter (OpenAI-compatible endpoint) — when set, the "openai"
    # provider talks to this host/key instead of api.openai.com directly,
    # by explicit user instruction overriding ARCHITECTURE.md §7.12's
    # three-direct-adapter design (see docs/DECISIONS.md).
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"


@lru_cache
def get_settings() -> Settings:
    """Cached singleton accessor. Call this instead of constructing ``Settings()``.

    ``api_key`` has no default because it must come from the environment, so
    static analysis can't see that ``pydantic-settings`` supplies it at
    runtime — hence the narrow, necessary ignore below.
    """
    return Settings()  # type: ignore[call-arg]
