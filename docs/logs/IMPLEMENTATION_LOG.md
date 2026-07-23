# Implementation Log

## Task 0.1 — Initialize repository and ignore rules

**Status:** ✅ Completed

### Summary

- Initialized the repository foundation.
- Added `README.md`.
- Added the MIT `LICENSE`.
- Configured `.gitignore`.
- Configured `.dockerignore`.
- Configured `.editorconfig`.
- Initialized the documentation structure.

### Validation

- Repository remains clean after creating a local `.env`.
- No dependencies installed.
- No architecture changes.

### Pull Request

PR #1

### Result

- Self-reviewed.
- Merged into `main`.
- Branch deleted.

## Task 0.2 — Python tooling configuration

**Status:** ✅ Completed

### Summary

- Added `pyproject.toml`: project metadata, frozen-stack dependencies
  (major-version-pinned only where the plan specifies a version), and a
  `dev` extra for ruff/mypy/pytest/pytest-asyncio/respx/factory-boy/coverage.
- Configured Ruff (line length 100; `E,F,I,N,UP,B,SIM,TID`) with
  `flake8-tidy-imports` banned-api + per-file-ignores encoding the §3.3
  module boundaries.
- Configured mypy: strict mode for `ragcrawl.core`, `ragcrawl.frontier`,
  `ragcrawl.versioning`, `ragcrawl.indexing`; standard settings elsewhere.
- Configured pytest (`testpaths`, `unit`/`integration`/`e2e`/`chaos`
  markers, `asyncio_mode = auto`) and coverage (`source = ragcrawl`,
  `fail_under = 0`).
- Added the minimal `ragcrawl/__init__.py` package skeleton.

### Validation

- `ruff check .` passes clean.
- The module-boundary rule was proven directly: a scratch file under
  `ragcrawl/core/` importing `ragcrawl.tasks` correctly failed with
  `TID251`; the probe file was removed after verification.
- `mypy ragcrawl` was not executed — mypy is not installed in this
  environment and installing dependencies was out of scope for the task.
- No dependencies installed. No architecture changes.

### Pull Request

PR #2

### Result

- Self-reviewed.
- Merged into `main`.
- Branch deleted.

## Phase 1, Batch A — Tasks 1.1 through 1.5

**Status:** ✅ Completed

### Summary

- **1.1 Settings module** — added `ragcrawl/core/config.py`: a
  `pydantic-settings` `Settings` class covering every tunable named in
  `ARCHITECTURE.md` (role, DB/Redis, worker concurrency, logging, API auth,
  crawl politeness, fetch limits, render timeout, chunking, embeddings/
  reranker, retrieval/diversity, LLM provider adapter). Only `api_key` is a
  required field with no default. Cached singleton via `get_settings()`.
  Expanded `.env.example` to match every field.
- **1.2 Structured logging** — added `ragcrawl/core/logging.py`:
  `configure_logging()` wires structlog through stdlib `logging` (JSON in
  prod, console renderer in dev), with `trace_id` bound via
  `structlog.contextvars` so it's isolated per `asyncio` task and survives
  across the API → task boundary. Helpers: `new_trace_id()`, `bind_trace()`,
  `get_trace_id()`.
- **1.3 DB and Redis clients** — added `ragcrawl/core/db.py` (sync engine
  for workers/CLI, async engine for the API, `session_scope()` /
  `async_session_scope()` context managers that commit-or-rollback, sync +
  async `ping()`) and `ragcrawl/core/redis.py` (sync + async client
  factories, `LuaScriptRegistry` for the atomic cross-worker primitives
  Phase 2 needs, sync + async `ping()`).
- **1.4 SQLAlchemy models** — added `ragcrawl/core/enums.py` (every
  enumerated field as a real `Enum`, not an inline string) and
  `ragcrawl/core/models.py` (all nine entities from `ARCHITECTURE.md` §8:
  `Domain`, `CrawlJob`, `Page`, `PageVersion`, `Document`, `Chunk`,
  `DeadLetter`, `QaTrace`, `EvalRun`), plus `config/schema.sql` as a
  reference DDL dump. Two schema-level calls not spelled out verbatim in the
  architecture — UUID primary keys, and `domains` keyed by its natural key
  `host` rather than a surrogate id — are recorded in `docs/DECISIONS.md`,
  along with the `PageState`/`ExtractionStatus` enum value sets.
- **1.5 Schema bootstrap** — added `bootstrap_schema()` to
  `ragcrawl/core/db.py`: enables `vector` + `pg_trgm`, runs
  `Base.metadata.create_all()`, then idempotently creates the HNSW
  (`chunks.embedding`) and GIN (`chunks.tsv`) indexes via explicit
  `CREATE INDEX IF NOT EXISTS` DDL — a deliberate belt-and-suspenders step
  since `create_all()` never retroactively indexes an already-existing
  table, and Alembic is not in use. Exposed as
  `python -m ragcrawl.cli bootstrap` via `ragcrawl/cli/__main__.py` +
  `ragcrawl/cli/admin.py` (plain `argparse`, not Typer — not in the frozen
  dependency set).
- Added `pydantic-settings`, `redis`, and `psycopg[binary]` to
  `pyproject.toml` (all used directly by the above, all within the frozen
  stack's Database/Redis/config rows).
- Added unit tests (`tests/unit/core/test_config.py`,
  `test_logging.py` — no I/O) and integration tests
  (`tests/integration/core/test_clients.py`, `test_models.py`,
  `test_bootstrap.py` — require a real Postgres+pgvector and Redis) plus
  `tests/conftest.py` shared `settings`/`engine` fixtures.
- Updated `Makefile`'s `check`/`test`/`test-unit`/`test-integration` targets
  to actually run `mypy` and `pytest` now that dependencies and tests exist;
  `up`/`down`/`logs` remain pending on Task 1.6/1.12's Compose file.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl` (strict on `core/`): clean.
- `pytest -m unit`: passing (no I/O).
- `pytest -m integration`: requires a reachable Postgres+pgvector and Redis,
  which do not exist in this environment yet (Task 1.6/1.12) — not run
  here; written against the same fixtures Task 1.6 will stand up.
- No architecture changes. No new dependencies outside the frozen stack.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 1, Batch B — Tasks 1.6 through 1.10

**Status:** ✅ Completed

### Summary

- **1.6 Compose infra** — added `docker-compose.yml`: `postgres`
  (`pgvector/pgvector:pg16`) and `redis` (`redis:7-alpine`, AOF
  `--appendonly yes --appendfsync everysec`), both with named volumes,
  health checks, `127.0.0.1`-only published ports, resource limits, and
  `restart: unless-stopped` on a shared `ragcrawl-net` network. Added
  `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB` to `.env.example` to
  back the container's own bootstrap, kept in sync with `DATABASE_URL`.
  Wired `Makefile`'s `up`/`down`/`logs` to real `docker compose` commands.
- **1.7 Backend Dockerfile + entrypoint** — added a multi-stage `Dockerfile`
  (builder installs the frozen dependency set into a venv; runtime copies
  only the venv onto a slim, non-root base) and `entrypoint.sh`, which
  dispatches `$ROLE` into `api`/`scheduler`/`fetch-worker`/`process-worker`/
  `embed-worker` (render-worker is deliberately not a case here — that's
  1.8's separate image). Removed `README.md` from `.dockerignore` since
  `pyproject.toml`'s `readme` field needs it present at build time.
- **1.8 Playwright risk spike** — added `Dockerfile.playwright` (based on
  `mcr.microsoft.com/playwright/python:v1.61.0-noble`, Firefox/WebKit/ffmpeg
  pruned), `scripts/playwright_smoke.py`, and a minimal
  `scripts/playwright_smoke_fixture.html` (the real nginx fixture site is
  Task 9.1). Pinned `playwright==1.61.0` in `pyproject.toml` to match the
  base image tag exactly. **Risk spike passed**, built and run for real:
  Chromium launches headless, non-root, renders post-JS text, exits 0,
  ~142MiB observed via `docker stats`.
- **1.9 LLM connectivity risk spike** — added `scripts/llm_smoke.py`,
  checking Anthropic, OpenAI, and Ollama with a small prompt each; reports
  per-provider availability/latency/response and exits 0 if at least one
  is reachable. **Run for real**: Ollama confirmed genuinely reachable
  (local install, `/api/generate` round-trip) using the locally-present
  `phi:latest` model — the project's configured default,
  `llama3.1:8b`, was not pulled in this environment (large download).
  Anthropic/OpenAI correctly reported "not configured" (no real keys
  available here). Recorded as a partial pass / active risk in
  `DECISIONS.md` rather than claimed as fully green.
- **1.10 Celery application skeleton** — added `ragcrawl/tasks/app.py`:
  Redis broker/backend from `Settings`, five declared queues (`q.fetch`,
  `q.render`, `q.process`, `q.embed`, `q.dlq`) with Redis priority support,
  `task_routes` by task-name pattern, per-role `task_annotations` for
  `time_limit`/`soft_time_limit`, `task_acks_late` +
  `task_reject_on_worker_lost` + `worker_prefetch_multiplier=1`, a
  `visibility_timeout` of 600s asserted (by unit test) to exceed every
  task's `time_limit`, and a `ping` verification task. Added
  `tests/unit/tasks/test_app.py` (the visibility_timeout assertion) and
  `tests/integration/tasks/test_app.py` (real Redis + an embedded Celery
  worker round-tripping `ping`). Added a `[[tool.mypy.overrides]]` for
  `celery.*`/`kombu.*` (`ignore_missing_imports` — neither ships type
  stubs).

### Review notes (1.10)

Two real bugs were caught in review before merge and fixed: a
`task_acts_late` typo (silently left the real `task_acks_late` at its
default `False`, defeating the task's core purpose) and a `ping` route
written as `"ragcrawl.tasks.app.ping.*"` (wildcard never matches the
literal task name, so `ping` silently fell through to the default `celery`
queue instead of `q.fetch`). Both were confirmed via direct inspection of
`app.conf`/`app.amqp.router.route(...)` before and after the fix. A third
issue — `celery.contrib.testing.worker`'s built-in `perform_ping_check`
asserting a `celery.ping` task that no longer exists on Celery 5.6 — was a
gap in the example test code, not the task code; fixed with
`perform_ping_check: False`. Full detail in `docs/DECISIONS.md`.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl`: clean (after the celery/kombu override + one
  `# type: ignore[untyped-decorator]` on `ping`).
- `pytest -m unit`: **10/10 passing.**
- `pytest -m integration`: **10/10 passing**, against real Postgres+pgvector
  and real Redis (including the embedded Celery worker test).
- `docker build` for both `Dockerfile` and `Dockerfile.playwright`: succeed.
- No architecture changes. New dependency-set additions: none beyond what
  §1.3 already names; `playwright` moved from unpinned to `==1.61.0`
  (rationale in `DECISIONS.md`).

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.
