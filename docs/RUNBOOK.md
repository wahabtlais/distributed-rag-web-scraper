# Operator Runbook

How to run, scale, and recover the system. Sections marked **[PENDING]**
describe the intended mechanism from `ARCHITECTURE.md` / `IMPLEMENTATION_PLAN.md`
but the underlying component doesn't exist yet — each names the task that
will complete it.

## Setup

1. `cp .env.example .env` and fill in real values (never commit `.env`).
2. Bring up the full stack: `make up` (`docker compose up -d`) — brings up
   all nine services: `postgres`, `redis`, `api`, `scheduler`,
   `fetch-worker`, `render-worker`, `process-worker`, `embed-worker`,
   `flower` (`docker-compose.yml`, Task 1.12).

### Running tests/scripts on the host (outside Docker), on Windows

`.env`'s `DATABASE_URL`/`REDIS_URL` correctly use the Compose service names
(`postgres`/`redis`) for in-container use — those don't resolve from the
host. When overriding them for a host-side `pytest`/script run, use
**`127.0.0.1`, never `localhost`**:

```dotenv
DATABASE_URL=postgresql+psycopg://ragcrawl:<password>@127.0.0.1:5432/ragcrawl
REDIS_URL=redis://127.0.0.1:6379/0
```

On Windows, `localhost` resolves to both `::1` and `127.0.0.1`; if the
IPv6 attempt isn't answered (observed with Docker Desktop's port-forward
on this machine), every single connection pays a multi-second
failed-then-fallback tax before succeeding — measured at ~390x for
Postgres, ~69x for Redis (head-to-head re-measurement on 2026-07-26: 130.09s
vs 0.03s for one identical connection). This is the difference between the
integration suite taking under a minute and taking 29 minutes. Full
measurement and root-cause writeup in `docs/DECISIONS.md` (2026-07-25).

**Running the live API server (`uvicorn`) directly on a Windows host needs
one more workaround that plain `pytest` runs do not.** `uvicorn.run(...)` (and
its CLI) hardcodes `asyncio.ProactorEventLoop` as the loop factory on
`win32` (`uvicorn/loops/asyncio.py`) and passes it straight to
`asyncio.run(..., loop_factory=...)` — this **overrides any event loop
*policy*** a module sets at import time (`ragcrawl/core/db.py` sets
`WindowsSelectorEventLoopPolicy` at import for exactly this reason, but that
only helps callers — like pytest-asyncio — that create their loop via the
*policy*; it does nothing against a caller that supplies its own
`loop_factory` directly, which is what uvicorn does). `psycopg`'s async
driver refuses to run on `ProactorEventLoop` at all, so a bare
`uvicorn ragcrawl.api.main:app` on Windows starts fine and answers
`/health`, but every DB-touching route (`/ready`, `/api/v1/*`) fails with
`psycopg.InterfaceError: Psycopg cannot use the 'ProactorEventLoop'...`,
silently reported as `{"database": false}` since `ragcrawl.core.db.aping()`
swallows the exception. Confirmed directly by instrumenting `aping()` to
print the real exception, then removing the instrumentation once confirmed.
Work around it by driving `uvicorn.Server` yourself with your own
`loop_factory`, bypassing uvicorn's own Windows branch entirely:

```python
import asyncio
from uvicorn import Config, Server

config = Config("ragcrawl.api.main:app", host="127.0.0.1", port=8000)
asyncio.run(Server(config).serve(), loop_factory=asyncio.SelectorEventLoop)
```

Irrelevant in Docker (Linux always gets `SelectorEventLoop` from that same
uvicorn branch) — this only bites a Windows host running the API directly,
outside both Docker and pytest. Full writeup: `docs/DECISIONS.md`
(2026-07-26).

As of 2026-07-26 this is enforced in code, not just this note:
`Settings.database_url`/`Settings.redis_url`'s class-level defaults
(`ragcrawl/core/config.py`) themselves use `127.0.0.1`. Those defaults only
matter for host-side dev/test use — production always supplies a real
`DATABASE_URL`/`REDIS_URL` from `.env`. If you add a new fixture, script, or
test helper that opens its own `redis.Redis.from_url(...)` or builds its own
`Settings`/engine with an explicit host, use `127.0.0.1`, never `localhost`
— three separate spots in the test suite hardcoded `localhost` independently
before this was caught (`tests/conftest.py`, `tests/integration/tasks/
conftest.py`, `tests/unit/core/test_config.py`'s assertion), each silently
reintroducing the tax.

**Running the pytest suite requires a clean local Redis.** Celery queues are
durable — a message left over from an earlier, killed, or unrelated test
run survives in Redis indefinitely and gets redelivered (visibly, as
`"Restoring 1 unacknowledged message(s)"` in worker output) the next time
`celery_session_worker` starts, executing against whatever the *current*
run's database happens to contain. `tests/integration/tasks/conftest.py`
purges `q.fetch`/`q.render`/`q.process`/`q.embed`/`q.dlq` automatically
before the worker starts, but if the whole suite behaves strangely after an
interrupted previous run (Ctrl-C mid-test, a killed pytest process), flush
manually first: `docker exec <redis-container> redis-cli FLUSHALL`.

**The test schema is bootstrapped once per pytest session, not once per
test** (`tests/conftest.py`'s `_session_engine`), for the connection-tax
reasons above, and is deliberately never dropped at session end —
`bootstrap_schema` is idempotent, and dropping it raced against a
still-in-flight Celery task in the session-scoped worker thread
(`docs/DECISIONS.md`, 2026-07-26). Do not add a `Base.metadata.drop_all(...)`
call to any test that isn't tearing down its own, fully isolated engine
against a throwaway database — one already did (`test_bootstrap.py`) and
took down the schema for every test that ran after it in the same session.

**Because the schema now persists across pytest invocations (the point of
the change above) and this project deliberately has no Alembic** (only
`bootstrap_schema`'s `Base.metadata.create_all()`, `ARCHITECTURE.md`
§7.18), adding a column to an existing model or a wholly new table in
`ragcrawl/core/models.py` will **not** retroactively apply to the live
test database — `create_all()` only creates tables that don't exist yet,
never `ALTER TABLE`s one that does. If a test starts failing with
`UndefinedColumn`/`UndefinedTable` right after a models.py change, reset
the schema once by hand:

```python
from ragcrawl.core.config import Settings
from ragcrawl.core.db import build_engine
from ragcrawl.core.models import Base
engine = build_engine(Settings(api_key="test-key", _env_file=None))
Base.metadata.drop_all(engine)
```

The next test run's `bootstrap_schema()` recreates everything from the
current models (`docs/DECISIONS.md`, 2026-07-26).

## Frontend Type Generation (Task 7.8)

`make types` (`scripts/generate-types.sh`) regenerates
`frontend/src/api/generated.ts` from the API's own OpenAPI schema — run it
after any change to a router's `response_model`/request schema, before
building the frontend. It needs only a Python environment with the
project's dependencies installed (`create_app().openapi()` introspects
routes/schemas without touching Postgres/Redis) plus `npx` — no running
Docker stack required. `frontend/src/api/generated.ts` is committed and
marked `DO NOT EDIT`; `frontend/openapi.json` (the intermediate schema
dump) is regenerated every run and gitignored.

## Starting the System

- Full stack: `make up`, or `make demo` for the one-command seeded demo
  path **[PENDING Task 11.1]**.
- Scale a role independently, e.g. fetch workers:
  `docker compose up -d --scale fetch-worker=8 fetch-worker` (the
  mechanism behind the F9 horizontal-scaling demonstration —
  `ARCHITECTURE.md` §17.1; see `make benchmark WORKERS=n`, Task 2.18).
  No `container_name` is set on any scalable role specifically so this
  works — Compose refuses `--scale` on a service with a fixed name.
- Flower (queue depths, worker roster): <http://127.0.0.1:5555>.
- API: <http://127.0.0.1:8000> (`/health`, `/ready`, `/api/v1/crawl`).

## Stopping the System

- `make down` (`docker compose down`).
- Workers drain gracefully on `SIGTERM`: stop accepting new tasks, finish
  in-flight work within a grace period, then exit (`ARCHITECTURE.md` §10.1).

## Troubleshooting

| Symptom | Likely cause | Check |
|---|---|---|
| `/ready` returns 503 | Postgres or Redis unreachable | `docker compose ps`; container health checks |
| A domain stops being crawled | Circuit breaker open | Redis: `HGETALL breaker:{host}`; `domains.breaker_state` via `GET /api/v1/domains` |
| Crawl progress stalled | Queue backlog on one role | Flower (<http://127.0.0.1:5555>) — queue depths; `GET /api/v1/stats` |
| Task keeps failing silently | Landed in the DLQ | `dead_letters` table, grouped by `error_type`; `GET /api/v1/dlq` |
| `celery -A ragcrawl.tasks.app worker` never picks up a dispatched task | Task's module was never imported by `ragcrawl/tasks/app.py` | Confirm the task module is in `app.py`'s bottom-of-file import block (Task 2.16 finding — see `docs/DECISIONS.md`) |

## Logs

- Structured JSON logs (`structlog`), one `trace_id` propagated from
  API request → task → subtask (echoed as the `X-Trace-Id` response
  header, Task 1.11), so a single request can be grepped across every
  service it touched (`ARCHITECTURE.md` §7.17).
- `make logs` (`docker compose logs -f`).

## Recovery

- **Dead-letter queue:** inspect via `GET /api/v1/dlq` (filterable, grouped
  by `error_type`), replay via `POST /api/v1/dlq/{id}/requeue` or
  `/requeue-bulk` once the root cause is fixed (Task 2.9, Task 7.7).
- **Circuit breaker stuck open:** `DEL breaker:{host}` in Redis once the
  target site is confirmed reachable again — no CLI/API reset command
  exists for this (the breaker's own half-open probe after its cooldown,
  `ragcrawl.frontier.breaker`, is the normal recovery path; manual `DEL` is
  for when an operator wants to force it before the cooldown elapses).
- **Redis flushed:** no data loss for durable state — Postgres is the
  source of truth for everything except in-flight queue messages and
  ephemeral coordination state (rate-limit tokens, dedupe sets, the
  scheduler leader lock); AOF persistence additionally protects queued
  messages themselves. A flush *does* mean every domain's rate-limit
  bucket and circuit breaker resets to a clean state, and the scheduler
  leader lock is released (the standby, or the same instance, re-acquires
  within `_LEADER_TTL_SECONDS`, Task 2.16).
- **Postgres unavailable:** tasks retry with backoff until it returns; no
  manual intervention needed unless the outage exceeds the retry budget.
- **A crawl needs to stop without losing already-fetched data:**
  `POST /api/v1/crawl/{id}/pause` or `/cancel` (Task 2.15) — workers check
  `crawl_jobs.status` themselves and drop their own tasks for
  paused/cancelled jobs; the API never reaches into the broker to purge
  in-flight messages.

## Reindexing (Task 5.6/5.7)

`python -m ragcrawl.cli reindex` rebuilds indexed content from
`page_versions` alone — no network fetch. Exactly one of:

```bash
python -m ragcrawl.cli reindex --job <crawl-job-id>
python -m ragcrawl.cli reindex --domain example.com
python -m ragcrawl.cli reindex --all
```

Add `--force` to bypass chunk-hash reuse and re-embed every chunk (needed
after changing the embedding model, or `CHUNK_TARGET_TOKENS` — see
`docs/DECISIONS.md`, 2026-07-26, for the chunk-size setting only actually
taking effect from that fix onward). Without `--force`, unchanged chunks
are reused (no wasted embedding calls).

## Evaluation and Benchmarking (Task 10.2/10.3/10.4)

```bash
make eval                    # golden-set retrieval evaluation
python scripts/run-ablations.py   # reranker on/off, retrieval mode, chunk size
make benchmark WORKERS=4     # scaling benchmark at N fetch-worker replicas
```

`make eval` (`python -m ragcrawl.cli evaluate`) runs `eval/golden_set.yaml`'s
30 questions against whatever corpus is currently indexed, prints a
per-category metrics table (Recall@5, MRR, hit-rate, refusal accuracy), and
persists both an `eval_runs` row and a JSON artifact under `eval/results/`.
It needs a real indexed corpus first — for the golden set specifically,
that means the fixture site's referenced pages (see
`docs/DECISIONS.md`, 2026-07-26, for the exact targeted-seed approach used
to build one without crawling all ~600 fixture pages). `scripts/run-ablations.py`
runs several `make eval`-equivalent passes with one setting varied each
time (reranker, retrieval mode, `CHUNK_TARGET_TOKENS` + `reindex --force`
between chunk-size runs), persisting one `eval_runs` row per run.

## Interpreting `/stats` (Task 7.6)

`GET /api/v1/stats` is the single data source behind an operator's "is the
system healthy" question:

| Field | Meaning | Watch for |
| --- | --- | --- |
| `pages_per_minute` | Throughput over the last rolled-up window | Drops to ~0 with a non-empty queue → workers stuck or scaled to 0 |
| `error_rate` | Fraction of fetches failing | Sustained spike → a target site blocking, or a real bug |
| `dlq_depth` | Open dead letters | Growing → something is failing permanently; inspect `GET /api/v1/dlq` grouped by `error_type` |
| `workers_by_role` | Live worker count per role (`fetch`, `render`, `process`, `embed`) | A role showing 0 while its queue depth grows → that role's containers are down or crashed |
| `queue_depths` | Redis `LLEN` per queue | Persistently high on one queue → that role is the bottleneck; scale it (`docker compose up -d --scale <role>=N <role>`) |
| `fetch_latency_p50_ms` / `p95_ms` | Fetch latency distribution | `p95` far above `p50` → a few slow/render-escalated pages, not a systemic issue |
| `versions_created_last_hour` / `chunks_indexed_last_hour` | Real content change + indexing activity | Both near 0 during an active crawl → check `unchanged` counters on the crawl job; may just mean nothing on the target has actually changed |

## E2E Testing — Local Fixture Site (Task 9.1/9.2/9.3)

`make test-e2e` regenerates `tests/fixtures/site/` (not committed — see
`tests/fixtures/generate_site.py`), brings up the `fixture-site` nginx
container (`docker-compose.test.yml`, `test` profile, port 8090), and runs
`pytest -m e2e`. Needs Postgres, Redis, and a local Ollama with
`llama3.1:8b` pulled already reachable (same as any other real-LLM test in
this suite) — `tests/e2e/conftest.py` points the LLM fallback provider at
`127.0.0.1:11434` regardless of what `.env` says (that file's
`OLLAMA_BASE_URL` is the Compose service name, which doesn't resolve from
the host).

**Run E2E tests in their own `pytest` invocation, not combined with
`test-integration` in one process.** Task 9.2's crawl deliberately forces
`render_policy=ALWAYS`, driving far more cumulative load through the one
process-wide persistent Playwright browser (Task 2.11) than the rest of
the suite does — confirmed to intermittently destabilize that browser
(`TargetClosedError`/GPU command-buffer failures) for whichever
Playwright-dependent test happens to run afterward in the same process,
even though every affected test passes cleanly alone or with the
non-e2e suite run by itself. `make test-unit`, `make test-integration`,
and `make test-e2e` as separate invocations (or separate CI jobs) avoid
this entirely — only the catch-all `make test`/bare `pytest` target
combines everything into one process. Full writeup: `docs/DECISIONS.md`
(2026-07-26).

The fixture site's nginx has `etag off;` (`tests/fixtures/nginx.conf`) —
Task 9.3's incremental-crawl test regenerates fixture files by delete-then-
recreate, which gets new inodes every run, and Docker Desktop's Windows
bind-mount layer doesn't always invalidate its stat cache in lockstep with
that, producing a flapping `ETag` for a byte-identical file. Since the
point of that test is the crawler's own content-hash change-detection
tiers, not nginx's conditional-GET caching, ETags are switched off rather
than debugged further.

## Chaos Testing — Worker Crash Mid-Crawl (Task 2.17)

Proves the headline fault-tolerance requirement (F11, ARCHITECTURE.md
§9.4): `task_acks_late=True` + `task_reject_on_worker_lost=True` means a
SIGKILLed fetch-worker's in-flight task is redelivered to a surviving
replica, so a crawl distributed across ≥2 fetch-worker replicas completes
with zero pages lost even if one replica is killed mid-crawl.

**Automated:** `make test-chaos` (`pytest -m chaos`,
`tests/chaos/test_worker_crash.py`) — starts a 120-page synthetic
multi-domain crawl, SIGKILLs one of 2 fetch-worker replicas once the
crawl is genuinely in flight, and asserts every page reaches a terminal
state (none lost, none stuck). Requires `postgres`, `redis`, and
`fetch-worker` scaled to ≥2 already running; skips itself with a clear
message otherwise.

**Manual reproduction (for the video):**

1. `docker compose up -d postgres redis`
2. `docker compose up -d --scale fetch-worker=2 fetch-worker`
3. `docker compose ps fetch-worker` — confirm 2 replicas are `Up`.
4. Start a crawl: `POST /api/v1/crawl` with ≥100 seed URLs (a real fixture
   site once Task 9.1 exists; `ragcrawl.tasks.fetch.admit_seed_urls` can
   also be called directly against any reachable HTTP target in the
   meantime).
5. Watch Flower (<http://127.0.0.1:5555>) — two `fetch-worker` entries
   actively consuming `q.fetch`.
6. Mid-crawl, kill one replica hard: find its container id with
   `docker compose ps -q fetch-worker`, then
   `docker kill --signal=SIGKILL <container-id>`.
7. Watch Flower: the killed worker disappears; the survivor keeps
   draining the queue, including the redelivered task the killed worker
   had in hand.
8. `GET /api/v1/crawl/{id}` once counters stop changing — `fetched +
   failed` equals the seed count; no page is left in `discovered`/`queued`
   state (`SELECT count(*) FROM pages WHERE job_id = :id AND state IN
   ('discovered','queued')` is `0`).
9. Bring the killed replica back for the next run:
   `docker compose up -d --scale fetch-worker=2 fetch-worker`.

**Known Phase-2 scope limit:** at-least-once redelivery can cause a
killed task's page to be fetched *twice*, which right now (before Phase
4's `page_versions`/content-hash idempotency exists) means one extra
`process_page`/`render_page` enqueue and one extra `fetched` counter
increment for that page — a real, documented gap, not something this
runbook or the chaos test hides. What's proven today is the part that
matters for F11: no page is ever permanently lost.

## Future Operational Notes

Deferred by design (`ARCHITECTURE.md` §21, Operations) — not gaps, but
consciously out of scope for this build: OpenTelemetry tracing across roles,
Prometheus/Grafana with SLO-based alerting, scheduled chaos testing,
blue/green deploys, and multi-tenant quotas/isolation.
