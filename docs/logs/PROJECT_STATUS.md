## Current Phase

Phase 2 — Distributed Crawling Core (complete, pending final live-Docker
verification of Tasks 1.12/2.17/2.18 — see "Notes for next session")

## Current Task

Awaiting approval to begin Phase 3 — Processing Pipeline.

## Completed Tasks

- ✅ 0.1 Initialize repository and ignore rules
- ✅ 0.2 Python tooling configuration
- ✅ 0.3 Makefile and documentation skeleton
- ✅ 1.1 Settings and configuration module
- ✅ 1.2 Structured logging with trace propagation
- ✅ 1.3 Database and Redis clients
- ✅ 1.4 SQLAlchemy models for all entities
- ✅ 1.5 Schema bootstrap and extension setup
- ✅ 1.6 Compose: Postgres and Redis with health checks
- ✅ 1.7 Backend Dockerfile and role entrypoint
- ✅ 1.8 ⚠ Risk spike: Playwright container proof
- ✅ 1.9 ⚠ Risk spike: LLM provider connectivity (partial — see DECISIONS.md active risk)
- ✅ 1.10 Celery application skeleton
- ✅ 1.11 FastAPI skeleton with health and readiness (backfilled — was skipped when Phase 2 work started)
- ✅ 1.12 Full six-role Compose topology with Flower (backfilled)
- ✅ 1.13 CI pipeline (backfilled)
- ✅ 2.1 URL canonicalization
- ✅ 2.2 robots.txt client
- ✅ 2.3 Redis Lua token bucket (rate limiting + concurrency semaphore)
- ✅ 2.4 URL dedupe set
- ✅ 2.5 Per-domain circuit breaker
- ✅ 2.6 Admission orchestration (canonicalize → dedupe → robots → breaker → rate limit)
- ✅ 2.7 HTTP fetcher (conditional GET, redirect+robots re-check, size/content-type gating)
- ✅ 2.8 Failure classification and retry policy (jitter, per-class backoff)
- ✅ 2.9 Dead letter capture (DeadLetterTask base, requeue-from-payload)
- ✅ 2.10 `fetch_page` task (admit-once design, breaker/rate-limit gates, escalation routing)
- ✅ 2.11 Playwright render adapter (persistent browser, resource blocking, recovery)
- ✅ 2.12 Render recipes (`config/sites.yaml`) and escalation heuristic
- ✅ 2.13 `render_page` task
- ✅ 2.14 Pagination discovery strategies
- ✅ 2.15 Crawl job API (`POST/GET /api/v1/crawl`, pause/resume/cancel)
- ✅ 2.16 Scheduler service with Redis leader election
- ✅ 2.17 Chaos test — worker crash mid-crawl (code complete; live 3-consecutive-run verification pending Docker build)
- ✅ 2.18 Scaling benchmark harness (code complete; live 2-vs-4-worker recorded runs pending Docker build)

## Notes for next session

- **Docker Compose topology now has all 6 roles + Flower** (`docker-compose.yml`,
  Task 1.12). `render-worker` builds from `Dockerfile.playwright`, which
  now installs the full `ragcrawl` package (it previously only shipped
  `scripts/`) so it can run a real Celery worker, not just the Task 1.8
  smoke test.
- **A real, previously-undiscovered deployment gap was found and fixed
  while building Task 2.16**: `ragcrawl/tasks/fetch.py`/`render.py`/`dlq.py`/
  `beat.py` were never imported by `ragcrawl/tasks/app.py`, so a real
  `celery -A ragcrawl.tasks.app worker` process would never have actually
  registered `fetch_page`/`render_page` — dispatched tasks would have sat
  in their queue forever, unconsumed. pytest never caught this because it
  imports each task module directly. Fixed with a bottom-of-file import
  block in `tasks/app.py`. Full writeup: `docs/DECISIONS.md` (2026-07-25).
- **`entrypoint.sh`'s `fetch-worker` role specifies `--pool=gevent`, but
  `gevent` was never a declared dependency** — would have crashed on
  startup. Added as a direct dependency (Task 1.12 finding).
- **The recurring "known false positive" config test is actually fixed
  now**, not just re-documented: `test_defaults_load_with_only_the_required_secret`
  used to fail whenever `DATABASE_URL`/`REDIS_URL` were exported host-side
  (the documented `127.0.0.1` convention) — which would also have failed
  on *every single CI run*, since Task 1.13's workflow necessarily sets
  those for the Postgres/Redis service containers. Fixed in the test
  itself (`monkeypatch.delenv` before asserting defaults). Full suite is
  209 passed / 1 skipped (chaos, correctly, when no scaled fetch-worker
  stack is up) even with both variables deliberately exported.
- **Design decision worth knowing before touching Phase 3/4**: `fetch_page`/
  `render_page` do not create `page_versions` rows — that table is
  append-only and only ever written by Task 4.3's version writer. Raw
  content currently travels through the Celery task chain itself
  (`raw_html`/`raw_hash` kwargs to `process_page`), a deliberate, documented
  interim deviation from "content moves through Postgres" until Phase 4
  exists. Full rationale: `docs/DECISIONS.md`.
- **Pending, not yet done**: the actual `docker compose build`/`up` run to
  live-verify Task 1.12 (`--scale fetch-worker=4` shows 4 replicas in
  Flower), Task 2.17 (3 consecutive chaos-test passes, screen capture for
  the video), and Task 2.18 (2-vs-4-worker benchmark JSON files committed
  to `benchmarks/results/`) was still building (torch/sentence-transformers
  are large) when this session's context needed to move on to writing this
  status update — all the code is written and unit/integration-tested, but
  these three specific DoDs need a live run to actually confirm. Do this
  first, before starting Phase 3.
- Postgres password for local (non-Compose) runs is `postgres` (not the
  original `changeme` scaffolding — changed earlier in the project).

## Current Branch

feat/phase1-batch-a-foundation
