# Distributed RAG Web Scraper

[![CI](https://github.com/wahabtlais/distributed-rag-web-scraper/actions/workflows/ci.yml/badge.svg)](https://github.com/wahabtlais/distributed-rag-web-scraper/actions/workflows/ci.yml)

A distributed, fault-tolerant web scraping framework with a Retrieval-Augmented
Generation (RAG) layer on top. The system crawls static and JavaScript-rendered
sites at scale, cleans and versions the extracted content, indexes it as
vectors and full-text search, and exposes it through a REST API and a web UI —
including a question-answering endpoint that returns generated answers
grounded in the scraped corpus, with citations back to specific source URLs
and version numbers.

## Architecture Summary

One Python package, one Docker image — each container's role (`api`,
`scheduler`, `fetch-worker`, `render-worker`, `process-worker`,
`embed-worker`) is selected by `$ROLE` at the entrypoint. PostgreSQL is the
single source of truth for relational data, vectors (`pgvector`, HNSW), and
keyword search (`tsvector`); Redis is used only for ephemeral coordination —
Celery's broker, rate-limit token buckets, dedupe sets, circuit-breaker
state, and the scheduler's leader lock. Workers are stateless and coordinate
solely through the queue and the shared database, so any worker can process
any task and a crashed worker's in-flight task is redelivered rather than
lost (`task_acks_late` + `task_reject_on_worker_lost`).

```text
seed URL → admit (canonicalize → dedupe → robots → breaker → rate limit)
        → fetch (conditional GET, escalate to Playwright render if needed)
        → extract (boilerplate/tables/metadata/documents) → version
          (raw_hash → clean_hash tiered change detection)
        → chunk → embed (only changed chunks) → hybrid index (vector + FTS)
        → served via /search and /ask (retrieve → diversify → rerank →
          generate → cite)
```

See `docs/ARCHITECTURE.md` for the full design (with rejected alternatives
for every technology choice), `docs/IMPLEMENTATION_PLAN.md` for the phased
build plan, `docs/DECISIONS.md` for the engineering decision log built up
while implementing it, and `docs/diagrams/` for the architecture, URL
lifecycle, and sequence diagrams.

## Technology Stack

| Layer | Technology |
| --- | --- |
| Language | Python 3.12 |
| API framework | FastAPI + Uvicorn |
| Validation | Pydantic v2 |
| Database | PostgreSQL 16 |
| Vector store | pgvector (HNSW, cosine) |
| Keyword search | Postgres `tsvector` + `pg_trgm` |
| ORM | SQLAlchemy 2.x |
| Task queue | Celery 5.4 on Redis |
| Cache / coordination | Redis 7 |
| HTTP client | httpx |
| JS rendering | Playwright (Chromium) |
| HTML parsing | selectolax, trafilatura |
| PDF extraction | pypdf |
| Embeddings | `BAAI/bge-small-en-v1.5` (sentence-transformers) |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| LLM | Anthropic / OpenAI / Ollama (provider adapter, automatic fallback) |
| Frontend | React 18 + Vite + TypeScript + Tailwind + TanStack Query |
| Containers | Docker + Docker Compose |
| CI | GitHub Actions |

## Project Status

Phases 1–10 complete (foundation, crawling, rendering, processing/versioning,
indexing, RAG, API, frontend, testing hardening, evaluation). See
`docs/logs/PROJECT_STATUS.md` for phase-by-phase detail and
`docs/DECISIONS.md` for the engineering decisions and real bugs found and
fixed along the way.

## Repository Structure

```text
distributed-rag-web-scraper/
├── ragcrawl/            # the one Python package — every role's code
│   ├── api/             # FastAPI app: routers, schemas, deps, errors
│   ├── cli/             # bootstrap, reindex, evaluate, seed, benchmark
│   ├── core/            # config, db, models, enums, logging, redis
│   ├── extract/         # boilerplate/tables/metadata/documents/links
│   ├── fetcher/         # HTTP fetch, Playwright render, recipes, escalation
│   ├── frontier/        # canonicalize, dedupe, robots, breaker, politeness
│   ├── indexing/        # chunker, embedder, diffing, pgvector store
│   ├── rag/             # retrieval, rerank, context, LLM providers, engine
│   ├── tasks/           # Celery app + fetch/render/process/index/beat tasks
│   └── versioning/      # change detection, diffing, recrawl scheduling
├── frontend/            # Vite + React + TypeScript SPA (Ask, Search, Crawls)
├── tests/
│   ├── unit/            # no I/O
│   ├── integration/     # real Postgres + Redis
│   ├── e2e/             # full pipeline against the local fixture site
│   ├── chaos/           # fault injection (worker kill, breaker trip, poison message)
│   └── fixtures/        # generate_site.py — the offline nginx fixture corpus
├── eval/                # golden_set.yaml + evaluation run artifacts
├── benchmarks/          # scaling benchmark results
├── config/sites.yaml    # per-site render recipes + demo seed config
├── docs/                # ARCHITECTURE.md, IMPLEMENTATION_PLAN.md, DECISIONS.md,
│                        # RUNBOOK.md, COMPLIANCE.md, REPORT.md, diagrams/
├── scripts/             # generate-types.sh, run-ablations.py, record-benchmark.sh
├── Dockerfile           # api/scheduler/fetch/process/embed-worker roles
├── Dockerfile.playwright # render-worker role (needs Chromium)
└── docker-compose.yml   # full 7-service stack + Flower
```

## Quickstart

```bash
cp .env.example .env
make demo
```

That brings up the full stack (Postgres, Redis, API, scheduler, all four
worker roles, Flower) plus a local, offline nginx fixture site to crawl
(no internet access needed or used), bootstraps the schema, seeds a real
crawl, and prints where to look:

- API: <http://127.0.0.1:8000/api/v1> (liveness: `/health`, readiness: `/ready`)
- Flower (queues, worker roster): <http://127.0.0.1:5555>
- Frontend: `cd frontend && npm install && npm run dev`, then open
  <http://localhost:5173>

For just the backend, without seeding: `make up`. To stop everything:
`make down`.

## API Endpoints

All routes below are prefixed `/api/v1` except `/health`/`/ready`. Full
request/response schemas: `GET /openapi.json` once the API is running, or
`frontend/src/api/generated.ts` (typed, generated via `make types`).

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness — always fast, no dependency checked |
| GET | `/ready` | Readiness — Postgres and Redis both reachable |
| POST | `/crawl` | Start a crawl job |
| GET | `/crawl/{job_id}` | Crawl status and progress counters |
| POST | `/crawl/{job_id}/pause` \| `/resume` \| `/cancel` | Job lifecycle control |
| GET | `/pages` | Cursor-paginated page list, filterable |
| GET | `/pages/{page_id}` | A page and its current version |
| GET | `/pages/{page_id}/versions` | Version history |
| GET | `/pages/{page_id}/versions/{version_no}` | One version, with diff-from-previous |
| GET | `/search` | Hybrid vector + keyword retrieval |
| POST | `/ask` | RAG question answering, streamed (SSE) or full-payload |
| POST | `/summarize` | Summarize a page or an entire domain |
| GET | `/stats` | Throughput, DLQ depth, worker roster, queue depths |
| GET | `/dlq` | Dead letters, filterable, grouped by error type |
| POST | `/dlq/{id}/requeue` \| `/requeue-bulk` | Replay failed tasks |
| GET | `/domains` | Per-domain politeness config, robots/breaker state |
| PATCH | `/domains/{host}` | Update a domain's crawl policy (never looser than robots.txt) |

## Configuration Reference

Every variable is documented inline in `.env.example` with the
`ARCHITECTURE.md` section that justifies it; `ragcrawl/core/config.py` is the
single place that reads them (no other module reads `os.environ` directly).
The ones worth knowing up front:

| Variable | Meaning |
| --- | --- |
| `ROLE` | Which of the six roles this container runs (`api`, `scheduler`, `*-worker`) |
| `DATABASE_URL` / `REDIS_URL` | Compose service hostnames in `.env`; use `127.0.0.1` for host-side scripts (see `docs/RUNBOOK.md`) |
| `API_KEY` | Required — no default; protects mutating/expensive endpoints |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `OLLAMA_BASE_URL` | LLM providers, tried in a documented fallback order — none are required (Ollama needs no key) |
| `RERANKER_ENABLED` | Toggle the cross-encoder reranking stage |
| `CHUNK_TARGET_TOKENS` | Target chunk size for the indexing pipeline |

## Scaling

Scale any worker role independently — no `container_name` is set on scalable
roles specifically so `--scale` works:

```bash
docker compose up -d --scale fetch-worker=8 fetch-worker
```

Watch the roster and queue depths in Flower (<http://127.0.0.1:5555>) or via
`GET /api/v1/stats`. `make benchmark WORKERS=n` runs the scaling benchmark
harness against a fully self-contained synthetic-domain target (no real
network calls); results land in `benchmarks/results/`.

## Testing

```bash
make check              # ruff + mypy + fast unit tests
make test-unit           # unit only (no I/O)
make test-integration     # real Postgres + Redis required
make test-e2e             # full pipeline against the local fixture site
make test-chaos           # fault injection (worker kill, breaker trip, poison message)
make coverage             # coverage gates: >=60% frontier/versioning/indexing, >=40% overall
make eval                 # golden-set retrieval evaluation (Recall@5, MRR, hit-rate)
```

Run test categories in **separate invocations**, not all combined in one
`pytest` process — see `docs/RUNBOOK.md`'s note on Playwright resource
exhaustion under sustained combined-suite load. CI (`.github/workflows/ci.yml`)
already runs them this way: unit+integration on every push, e2e+chaos on
pull requests only.

## Documentation

- `docs/ARCHITECTURE.md` — the frozen design, with every technology
  decision and its rejected alternatives.
- `docs/IMPLEMENTATION_PLAN.md` — the phased build plan this was implemented
  against.
- `docs/DECISIONS.md` — the engineering decision log: real bugs found (and
  fixed) while implementing, with root cause, fix, and rejected alternatives
  for each.
- `docs/RUNBOOK.md` — operator runbook: scaling, DLQ recovery, breaker reset,
  reindexing, reading `/stats`, and known environment-specific gotchas.
- `docs/COMPLIANCE.md` — robots.txt/ToS review per crawled domain, with real
  skipped-URL counts from actual crawls.
- `docs/REPORT.md` — the assembled final report: retrieval quality results,
  ablation studies, scaling results, and an honest account of what was cut.
