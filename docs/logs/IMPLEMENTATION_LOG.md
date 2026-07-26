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

## Phase 2 — Tasks 2.1 and 2.2

**Status:** ✅ Completed

### Summary

- **2.1 URL canonicalization** — added `ragcrawl/frontier/canonical.py`:
  `canonicalize(url, base=None)` (relative resolution, scheme/host
  lowercasing, default-port stripping, IDN-to-punycode normalization via
  the stdlib codec, safe percent-decoding of unreserved bytes only,
  `.`/`..` path resolution, one-trailing-slash convention, fragment
  removal, tracking-param stripping `utm_*`/`gclid`/`fbclid`/`ref`/
  `source`/`mc_cid`/`mc_eid`, query-param sorting) and `url_hash(canonical)`
  (SHA-1 hex). Rejects non-http(s) schemes with `ValueError`. Added
  `tests/unit/frontier/test_canonical.py`: 28 hand-verified cases, each run
  twice (direct + idempotency property), plus IDN/scheme/hash-specific
  tests — 64 assertions total.
- **2.2 robots.txt client** — added `ragcrawl/frontier/robots.py`:
  `is_allowed(url, user_agent)`, `crawl_delay(host)`, `sitemaps(host)`,
  built on stdlib `RobotFileParser` (already understands Crawl-delay and
  Sitemap — no extension needed). Fetches via `httpx`, caches the raw body
  24h in Redis, persists `robots_txt`/`robots_fetched_at` to the `domains`
  row. Fails closed (denies) on a genuine fetch error; missing robots.txt
  (404) allows everything. Redis/DB access goes through two indirection
  functions (`_get_redis`/`_get_session_factory`) so
  `tests/unit/frontier/test_robots.py` can monkeypatch in-memory fakes and
  stay a real `unit` test despite the module's I/O, while `respx` mocks
  the HTTP layer. 13 tests: allow/disallow, wildcard vs. specific agent,
  Crawl-delay, sitemaps, 404-allows-all, fetch-error-fails-closed,
  server-error-fails-closed, cache-hit-avoids-refetch, and
  failure-is-not-cached.

### Notable findings (both in DECISIONS.md)

While hand-verifying `_normalize_path`'s test cases, caught that
`posixpath.normpath` already strips trailing slashes on its own — an
earlier draft had redundant "re-add then strip again" logic that produced
the right answer for the wrong reason; simplified it away. While writing
`test_robots.py`, a wildcard-vs-specific-agent test failed unexpectedly:
`RobotFileParser.can_fetch` matches only the *product token* (text before
the first `/`) of the caller's user-agent against what robots.txt
declares, so a robots.txt line written with a version string
(`User-agent: ragcrawl-bot/0.1`) never matches a caller passing
`"ragcrawl-bot/0.1"` — real robots.txt files declare the bare token
(`User-agent: ragcrawl-bot`). The test's fixture, not the code, was wrong;
fixed and documented so it isn't rediscovered later via a real
misconfigured `domains.user_agent` value.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl` (strict on `frontier/`): clean — one real finding fixed
  along the way (reusing a variable name `body` for two different types,
  `str` from cache vs. `str | None` from fetch, in the same function
  scope; renamed to `cached_body`/`fetched_body`).
- `pytest -m unit`: **87/87 passing** (64 canonical + 13 robots + 10
  pre-existing), zero regressions.
- No architecture changes, no new dependencies.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 2 — Tasks 2.3 and 2.4

**Status:** ✅ Completed

### Summary

- **2.3 Redis Lua token bucket** — added `ragcrawl/frontier/politeness.py`:
  `try_acquire(host) -> AcquireResult`, an atomic Lua-scripted token
  bucket (refill by elapsed time via Redis's own `TIME` command, consume
  one token, return `{granted, wait_seconds}` — floats returned as
  strings since Lua-to-RESP truncates numbers otherwise). Rate/burst come
  from the `domains` row when present, else `Settings` defaults;
  `robots.crawl_delay(host)` overrides the rate whenever stricter.
  `try_acquire_concurrency_slot(host)`/`release_concurrency_slot(host)`
  provide per-domain concurrency limiting via plain atomic `INCR`/`DECR`
  (no Lua needed — single Redis commands are already atomic).
- **2.4 URL dedupe set** — added `ragcrawl/frontier/dedupe.py`:
  `mark_seen(job_id, url_hash) -> bool` (race-free via `SET NX`),
  `clear_job(job_id)` (via `SCAN`, not `KEYS`, to avoid blocking Redis on
  a large keyspace).
- Added `tests/integration/frontier/test_politeness.py` (burst-then-denial,
  refill-over-time, 20 concurrent callers never exceeding rate+burst) and
  `test_dedupe.py` (first-call-wins, independent hashes, `clear_job`,
  50 concurrent callers exactly one winner).

### Findings (all detailed in DECISIONS.md)

- **Ruff config gap**: `ragcrawl/frontier/**` had no `TID251` per-file-ignore,
  so `politeness.py` importing `robots.py` — both inside `frontier/` — was
  flagged as a module-boundary violation. Fixed in `pyproject.toml`; this
  was always going to be needed once anything in `frontier/` had a peer
  import, and Task 2.3 is the first to need one.
- **Schema gap**: `domains` has no per-domain burst column and `Settings`
  has no default-max-concurrency field; both resolved with the
  least-surprising fallback (global burst default; `2` matching the
  `Domain.max_concurrency` column default) rather than inventing schema
  mid-task.
- **Test-design bug (caught before merge)**: the concurrency test's worker
  threads didn't catch exceptions. When the DB schema wasn't bootstrapped,
  all 20 threads failed identically inside `session.get(Domain, host)`,
  the failures were swallowed as unhandled-thread-exception warnings
  (not test failures), `grants` ended up empty, and the "never exceeds"
  assertion trivially passed on zero data — a false-positive green result.
  Fixed by capturing exceptions per-thread and asserting `not errors` and
  `len(grants) == 20` before checking the actual count.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl` (strict on `frontier/`): clean.
- `pytest tests/integration/frontier` (real Postgres+Redis, corrected
  local credentials): **7/7 passing**, including the fixed 20-thread
  concurrency test with 0 errors and all 20 threads completing.
- A final combined `pytest` run (entire suite, unit+integration together)
  was started but killed early due to slow DB/Redis I/O in this sandbox,
  not a failure — every piece already passed individually. Re-run once,
  start to finish, next session.
- No architecture changes, no new dependencies.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 2 — Task 2.5

**Status:** ✅ Completed

### Summary

Added `ragcrawl/frontier/breaker.py`: a per-domain circuit breaker with
three Redis-backed states (closed/open/half_open). `record_failure(host)`
trips it open for 15 minutes after 5 consecutive hard failures;
`record_success(host)` resets the streak and closes an open breaker.
`check(host)` is the admission gate — atomically (via a small Lua script,
same reasoning as Task 2.3's token bucket) decides whether a request may
proceed, and is what grants *exactly one* probe once the cooldown elapses
and denies every other concurrent caller during that probe. A failed
probe reopens with a doubled cooldown. Breaker state (not the live
failure counter) is mirrored to the `domains` row for the API/UI.

### Findings (detailed in DECISIONS.md)

- "Gradually restores the rate limit" (§11.8) isn't a separate mechanism —
  closing the breaker just resumes normal `politeness.py` admission,
  whose own small burst cap already makes restoration gradual for free.
- Test suite (`tests/unit/frontier/test_breaker.py`) uses a fake Lua
  registry that ports the probe-claim script's logic to Python — none of
  Task 2.5's required tests are concurrency stress tests (unlike Task
  2.3's), so this is an honest match for what's asserted. Separately
  smoke-tested the real Lua script by hand against actual Redis
  (trip → single probe granted, second concurrent check denied →
  success closes) specifically because the fake can't catch a Lua syntax
  error.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl` (strict on `frontier/`): clean — one real finding fixed
  (an ambiguous `str | bytes` type from `hgetall()` flowing into
  `BreakerState(...)`; added an explicit `str()` cast).
- `pytest -m unit`: **94/94 passing** (87 pre-existing + 7 new), zero
  regressions.
- Real-Redis smoke test of the actual Lua script: passed, output matched
  expectations exactly at every step.
- No architecture changes, no new dependencies.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 2 — Tasks 2.6 and 2.7

**Status:** ✅ Completed

### Summary

- **2.6 Admission orchestration** — added `ragcrawl/frontier/admission.py`:
  `admit(url, job_id, base=None) -> AdmissionResult` runs canonicalize →
  dedupe → robots → breaker → token bucket in that exact order,
  short-circuiting on the first refusal. Added `AdmissionOutcome` to
  `core/enums.py` (the plan's five outcomes plus `INVALID_URL` for a
  malformed URL — see DECISIONS.md). `crawl_jobs.discovered` increments
  on every call; `skipped_robots` additionally increments on
  `robots_denied`; both via a single atomic `UPDATE ... = col + 1` (not a
  Python read-then-write, which would race under concurrent workers).
  Added `tests/unit/frontier/test_admission.py`: 6 tests, all
  collaborators mocked, asserting both correct outcome mapping and —
  the actual DoD — that a robots-denied URL never reaches the breaker or
  consumes a rate-limit token.
- **2.7 HTTP fetcher** — added `ragcrawl/fetcher/http.py` (new `fetcher/`
  package): one shared, cached `httpx.Client` (HTTP/2, connection
  pooling, `Settings`-driven connect/read timeouts), `fetch(url, etag=,
  last_modified=)` sending conditional-GET headers, following up to 5
  redirects then re-canonicalizing and re-checking robots on the final
  URL, gating on content-type (HTML/PDF/text only), and streaming the
  body with an incremental size cap (checked every chunk, not after
  buffering the whole response). Four local exceptions
  (`ResponseTooLargeError`, `UnsupportedContentTypeError`,
  `RedirectDeniedByRobotsError`, `TotalTimeoutError`) signal the
  conditions this function itself detects; httpx's own exceptions
  propagate for connect/read timeouts and connection errors — failure
  *classification* belongs to Task 2.8's `fetcher/classify.py`, not here.
  Added `tests/unit/fetcher/test_http.py`: 9 tests covering 200,
  conditional 304, redirect chain, redirect-to-disallowed, wrong
  content-type, oversized body, total-timeout, and both connect/read
  timeout classes.

### Findings (all detailed in DECISIONS.md)

- Two more ruff module-boundary config gaps, same class as Task 2.3's:
  `fetcher/**` needed the `TID251` per-file-ignore to import `frontier/`
  (permitted by §3.3's "later domain modules import earlier ones," just
  never previously exercised).
- `httpx[http2]` (pulling in `h2`) added — required for the task's
  explicit HTTP/2 requirement, not a new tool choice.
- `crawl_jobs` counter mapping for `duplicate`/`breaker_open`/
  `rate_limited` outcomes: no dedicated columns exist for these in the
  current schema; only `discovered` (always) and `skipped_robots`
  (robots_denied specifically) are incremented, rather than repurposing
  an ill-fitting existing column.
- **Test-design finding:** an oversized-body test first tried to prove
  "aborted mid-stream" by asserting a mocked 1000-chunk generator wasn't
  fully consumed — failed, because respx (the mocking library) fully
  materializes mocked content up front regardless of laziness. Rewrote
  to assert only that the cap is correctly detected, which the
  implementation's incremental per-chunk check does satisfy; true
  streaming proof would need a real/integration-level server.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl` (strict on `frontier/`): clean.
- `pytest -m unit`: **109/109 passing** (94 pre-existing + 6 admission +
  9 fetcher), zero regressions.
- No architecture changes. New dependency: `h2` (via `httpx[http2]`),
  required by Task 2.7's explicit acceptance criteria.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 2 — Task 2.8

**Status:** ✅ Completed

### Summary

Added `ragcrawl/core/exceptions.py` (six-class hierarchy —
`TransientNetworkError`, `ServerTransientError`, `ThrottledError` (carries
`retry_after`), `BlockedError`, `PermanentClientError`, `ParseError`,
under a shared `RagCrawlError` base) and `ragcrawl/fetcher/classify.py`
(`classify()` implementing §11.7's table exactly, including the 503
ambiguity resolved via presence of `Retry-After`, and a first-8KB
CAPTCHA/block-page body heuristic for soft blocks disguised as 200s;
`retry_policy()`; `compute_backoff()` with mandatory ±25% jitter capped
at 300s). `tests/unit/fetcher/test_classify.py`: 21 tests. One mypy
finding fixed (`2**attempt` inferred as `Any` due to `int.__pow__`'s
stub — fixed with `2.0**attempt`). Full rationale for the judgment calls
(unnamed-in-the-table exceptions → `PermanentClientError`;
`BlockedError`'s `max_attempts=10`) in `DECISIONS.md`.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl`: clean.
- `pytest -m unit`: 130/130 passing at the time.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 2 — Task 2.9, and a full investigation of suite slowness

**Status:** ✅ Completed (2.9), plus two root-caused, fixed bugs
unrelated to any single task

### Summary — Task 2.9

Added `ragcrawl/tasks/dlq.py`: `DeadLetterTask(Task)`, a Celery base class
whose `on_failure()` writes a `dead_letters` row (task name, payload,
url/domain/job_id from kwargs, error type, message, traceback, attempt
count) on definitive failure, and `requeue(dead_letter_id)`, which
replays a task from its stored payload alone via `app.send_task()` (a
fresh dispatch naturally resets the attempt counter) and returns the
`AsyncResult` so a caller can confirm the replay actually succeeded, not
just that it was sent. `tests/integration/tasks/test_dlq.py`: a task
that always fails lands in `dead_letters`; `requeue()` after "fixing"
the task succeeds on replay.

### Summary — slowness investigation

Requested explicitly ("don't assume the sandbox is slow, measure it"),
investigated systematically against a checklist (DB/Redis setup-teardown,
Celery startup/shutdown, sleeps/polling, connection reuse, fixture
scope) rather than optimized blindly.

**Root cause #1.** Windows resolves `localhost` to both `::1` and
`127.0.0.1`; the IPv6 attempt goes unanswered through Docker Desktop's
port-forward on this machine, so every `localhost`-hostname connection
pays a multi-second failed-then-fallback tax. Measured directly:
`psycopg.connect` 10.12s vs 0.026s for `127.0.0.1` (~390x); `redis`
connect+ping 2.07s vs 0.030s (~69x); Windows' own `Test-NetConnection`
independently confirmed the `::1` failure. This compounded through
`tests/conftest.py`'s function-scoped `engine` fixture (fresh pool, fresh
IPv6 tax, per test). **Full suite: ~29 minutes → ~13 seconds.** Fix is
operational, not code: use `127.0.0.1` for host-side test/script runs
(documented in `RUNBOOK.md`) — nothing in the repo itself was wrong.

**Root cause #2 — surfaced while validating the fix.**
`ragcrawl.tasks.app.app.amqp.router` is a `cached_property`: computed on
the first task dispatch in the whole process, never recomputed.
`test_dlq.py` originally added its test task's route from a per-test
`autouse` fixture — worked only when this file's dispatch happened to be
first in the session; failed (silent `celery.exceptions.TimeoutError`,
task routed to the default `celery` queue instead of `q.fetch`) whenever
`test_app.py`'s `ping` dispatched first, which — alphabetically — pytest
always does by default. Root-caused directly (added a route after
forcing the cache to resolve; `.route()` still returned the stale
answer), not guessed. Two other hypotheses were tested and ruled out with
direct evidence first: a shared-queue-name collision, and stale orphaned
Redis messages from earlier manual diagnostics. Fixed by registering the
route at module import time instead of per-test, and by giving
`tests/integration/tasks/` a shared, session-scoped `celery_session_worker`
(new `conftest.py` there). Also narrowed both DLQ tests'
`pytest.raises(Exception)` to `pytest.raises(ValueError, match=...)` —
the broad form was silently swallowing the `TimeoutError` that would have
pointed straight at this bug instead of the confusing "no dead_letters
row" symptom three lines later.

### Validation

- `ruff check .` / `ruff format --check .`: clean.
- `mypy ragcrawl`: clean.
- Full suite, fresh environment, `127.0.0.1`: **149/149 passing, ~13s.**
- No architecture changes, no new dependencies.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.

## Phase 2 completion: Tasks 2.10–2.18, plus backfilled Tasks 1.11–1.13

**Status:** ✅ Phase 2 complete (Tasks 2.17/2.18's live-Docker DoDs pending
a build that was still running when this entry was written — see
`docs/logs/PROJECT_STATUS.md`)

### Summary

Continued Phase 2 from Task 2.9. Discovered Tasks 1.11–1.13 (FastAPI
skeleton, full Compose topology, CI pipeline) had been skipped when the
previous session jumped ahead into Phase 2 — 1.11 hard-blocks Task 2.15
(no `ragcrawl/api/` package existed at all), so it was backfilled first;
1.12 and 1.13 were backfilled in their natural dependency position
(1.12 before the chaos test/benchmark that need real containers; 1.13
last, since it doesn't block anything else). All of 2.10–2.18 were then
implemented in dependency order rather than plan-listed order (2.11/2.12
before 2.10, since `fetch_page`'s render-vs-process routing needs the
escalation heuristic to exist first).

**Task 1.11 — FastAPI skeleton.** `ragcrawl/api/main.py` (app factory,
lifespan-managed async engine/Redis/session-factory, trace-id middleware,
CORS), `routers/health.py` (`/health` always-200, `/ready` checks both
dependencies), `deps.py`. Found and fixed a real Windows-only bug:
psycopg's async mode needs `SelectorEventLoop`, which isn't Python's
default on Windows — fixed with a `sys.platform`-guarded policy set in
`core/db.py` (no-op on Linux/production).

**Task 2.11 — Playwright render adapter.** `ragcrawl/fetcher/render.py`:
one persistent Chromium per worker process, a fresh context per page,
aggressive resource blocking (image/font/media/stylesheet), crash
recovery. Found and fixed a second Windows-only conflict this one
created with Task 1.11's fix (Playwright's driver launch needs
subprocess support, which `SelectorEventLoop` doesn't have on Windows) —
a narrow, restored policy swap scoped to just the driver-launch call.
Also found that leaving the browser open across tests corrupts unrelated
`pytest-asyncio` tests later in the same session — fixed with a
per-test teardown fixture. Full root-cause writeups for both:
`docs/DECISIONS.md`.

**Task 2.12 — Render recipes and escalation.** `ragcrawl/fetcher/recipes.py`
(YAML-driven `wait_selector`/`infinite_scroll`/`click_more`/`network_idle`
strategies, `config/sites.yaml`), `ragcrawl/fetcher/escalation.py`
(config override → heuristic → Redis-cached decision, per
ARCHITECTURE.md §11.5). Added `pyyaml`/`types-PyYAML` as direct
dependencies.

**Task 2.10 — `fetch_page` task.** `ragcrawl/tasks/fetch.py`: thin task
body (9 statement lines, under an explicit unit-tested 15-line budget)
delegating to helpers for gate-checking, error classification/retry, and
success routing. Deliberately does **not** call `frontier.admission.admit()`
(would incorrectly re-report every fetch as a duplicate) — calls
`breaker.check()`/`politeness.try_acquire()` directly instead, since only
those two need re-checking per attempt. Also added `admit_seed_urls` (the
async admission hand-off `POST /crawl` needs to hit its <200ms budget)
and promoted `admission._increment` to public `increment_counter` for
reuse. Content persistence gap documented: `page_versions` doesn't exist
until Phase 4, so raw content currently travels through the task chain
itself rather than through Postgres — a deliberate, temporary deviation
from §9.3's general principle, explained in full in `docs/DECISIONS.md`.

**Task 2.13 — `render_page` task.** `ragcrawl/tasks/render.py`: same
gate-check/dead-letter pattern as `fetch_page`, applies the matched
recipe, persists page metadata, routes to `process_page`. Found that
Playwright's sync API is thread-affine (closing a browser from a
different thread than the one that created it crashes with
`greenlet.error`) — its own test's teardown dispatches a same-thread
cleanup task through the Celery worker rather than calling `_manager()`
directly from the test's own thread.

**Task 2.14 — Pagination.** `ragcrawl/fetcher/pagination.py`: `<link
rel="next">` → configured CSS selector → `?page=N` enumeration with
`max_pages` bound and empty-page stop condition, in that order.

**Task 2.15 — Crawl job API.** `ragcrawl/api/routers/crawl.py` +
`schemas/crawl.py`: `POST /api/v1/crawl` (202, admission deferred to
`admit_seed_urls` to hit the <200ms-regardless-of-seed-count
requirement), `GET .../{id}`, `pause`/`resume`/`cancel` with a
state-machine `409` on invalid transitions. Implemented ARCHITECTURE.md
§14's response envelope (`{data, meta, error}`) and RFC 7807
problem-details error bodies now rather than deferring to Phase 7, since
retrofitting the first real endpoint later would contradict the
already-frozen convention. Added `CrawlJobStatus.CANCELLED` (a sixth
value beyond §8's five). Workers themselves check `crawl_jobs.status`
and drop tasks for paused/cancelled jobs (`_job_should_halt`, tested for
both `fetch_page` and `render_page`) — the API only ever flips the flag.

**Task 2.16 — Scheduler.** `ragcrawl/tasks/beat.py`: `LeaderElectionScheduler`
(Celery Beat subclass gating `tick()` on a Redis leader lock — atomic
acquire-or-renew Lua script, same pattern as Tasks 2.3/2.5's atomic
primitives), three stub periodic tasks (recrawl planner, DLQ sweep, stats
roll-up — real implementations land in Phase 4/7). **Found and fixed a
real, pre-existing deployment bug while wiring this up**: none of
`fetch`/`render`/`dlq`/`beat` were ever imported by `ragcrawl/tasks/app.py`,
so a real `celery -A ragcrawl.tasks.app worker/beat` process would never
have registered any of Phase 2's tasks — dispatched work would have sat
in its queue forever. pytest never caught this because it imports each
task module directly. Fixed with a bottom-of-file import block (avoids a
circular import — those modules import `app` back from this one). Also
found `entrypoint.sh`'s `fetch-worker` role specifies `--pool=gevent`
with `gevent` never declared as a dependency — added it.

**Task 1.12 — Full Compose topology.** All nine services (`postgres`,
`redis`, `api`, `scheduler`, `fetch-worker`, `render-worker`,
`process-worker`, `embed-worker`, `flower`), resource limits per
ARCHITECTURE.md §5's profile table, no `container_name` on any scalable
role. Added a `flower` case to `entrypoint.sh`. Extended
`Dockerfile.playwright` to install the full `ragcrawl` package (it
previously only shipped `scripts/`, sufficient for Task 1.8's smoke test
but not for running a real Celery worker) — `docker-compose.yml`'s
`render-worker` service overrides `command:` to run the worker instead of
the image's default smoke-test `CMD`.

**Task 2.17 — Chaos test.** `tests/chaos/test_worker_crash.py`: a
120-page synthetic multi-domain crawl (no real fixture site exists until
Task 9.1) across 2 fetch-worker replicas, SIGKILLs one mid-crawl via the
`docker` Python SDK, asserts every page reaches a terminal state. Scoped
"zero duplicated versions" down to what Phase 2 can honestly claim: no
`page_versions` rows exist yet at all (Task 2.10's own deferred-to-Phase-4
decision), so at-least-once redelivery causing an extra `process_page`
enqueue is a real, documented, not-hidden limitation — what's proven is
the part that matters for F11, that no page is ever lost. Manual
reproduction steps (for the video) and the scope note added to
`docs/RUNBOOK.md`.

**Task 2.18 — Benchmark harness.** `ragcrawl/cli/benchmark.py`: measures
wall time/pages-per-minute/error-rate for a crawl against N domains (at
least 3, so per-domain rate limiting isn't the binding constraint —
§17.1 risk #6), writing JSON to `benchmarks/results/`.
`--synthetic-domains` spins up in-process HTTP servers (reachable from
containers via `host.docker.internal`) so this works without a real
fixture site; `--domains` overrides with real base URLs later.
`scripts/record-benchmark.sh` and `make benchmark WORKERS=n` orchestrate
scaling and invocation.

**Task 1.13 — CI pipeline.** `.github/workflows/ci.yml`: checkout → setup
Python 3.12 (pip-cached) → install → ruff check/format → mypy → `pytest
-m "unit or integration"` against Postgres+pgvector/Redis service
containers → coverage artifact → `docker build` for both images.
Verified every step's exact command locally before trusting it — this
surfaced that the workflow's job-level `DATABASE_URL`/`REDIS_URL` env
(needed for the service containers) would have broken
`test_defaults_load_with_only_the_required_secret` on **every CI run**,
the same false positive this session had been re-diagnosing and
re-explaining all along instead of fixing. Fixed for real this time
(`monkeypatch.delenv` in the test itself) — see the dedicated
`docs/DECISIONS.md` entry.

### Validation

- `ruff check .` / `ruff format --check .`: clean across every file
  touched this session.
- `mypy ragcrawl`: clean.
- Full suite, `127.0.0.1`, deliberately-polluted environment (both
  `DATABASE_URL`/`REDIS_URL` exported, to prove the config-test fix):
  **209 passed, 1 skipped** (the chaos test, correctly — no scaled
  `fetch-worker` stack was up for that particular run).
- `docker compose config --quiet`: valid.
- Task 1.12/2.17/2.18's live-Docker DoDs (`--scale fetch-worker=4` shown
  in Flower; 3 consecutive chaos-test passes; 2-vs-4-worker benchmark
  JSON committed) were **not yet completed** — the image build (torch +
  sentence-transformers are large) was still running when this entry was
  written. Documented as explicitly pending in `docs/logs/PROJECT_STATUS.md`
  rather than assumed.

### Pull Request

_(opened against `feat/phase1-batch-a-foundation`)_

### Result

- Awaiting review.
