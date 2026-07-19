# IMPLEMENTATION_PLAN.md
## Distributed RAG-Based Web Scraper Framework — Master Implementation Plan

**Owner:** Principal Software Engineering Lead
**Source of truth:** `ARCHITECTURE.md` (frozen)
**Executor:** Claude Code (VS Code), one task per session
**Budget:** ~48 hours wall clock, single developer
**Status:** Approved for execution

> **This document does not design anything.** Every technology, boundary, and pattern below is transcribed from the frozen architecture. Where I saw an opportunity to improve the design, it is recorded in **Appendix C — Potential Improvements** and is *not* reflected in the plan.

---

# 1. Project Goals

## 1.1 What we are building

A distributed, fault-tolerant web scraping framework with a Retrieval-Augmented Generation layer on top. The system crawls static and JavaScript-rendered sites at scale, cleans and versions the extracted content, indexes it as vectors, and exposes it through a REST API and a web UI — including a question-answering endpoint that returns generated answers grounded in the scraped corpus with citations back to specific source URLs.

The system must be genuinely distributed (multiple independent, stateless worker containers coordinating only through a queue and a shared database), must survive worker crashes, network timeouts, and IP blocks without losing work, and must demonstrate measurable speedup when workers are added.

## 1.2 Architectural philosophy (three sentences, memorize them)

1. **Modular monolith, distributed execution.** One Python package, one Docker image, six container roles selected by entrypoint. Microservice operational properties without microservice development tax.
2. **One database, many jobs.** PostgreSQL holds relational data, vectors (pgvector), and keyword search (`tsvector`). Declining to run three datastores is itself the design decision.
3. **Optimize architectural quality per unit of complexity.** Every component must earn its place. Rejections are as important as selections.

## 1.3 Frozen technology stack

**No substitutions. No additions without an explicit written amendment to `ARCHITECTURE.md`.**

| Layer | Frozen choice |
|---|---|
| Language | Python 3.12 |
| API framework | FastAPI + Uvicorn |
| Validation | Pydantic v2 (API **and** processing schema validation) |
| Database | PostgreSQL 16 |
| Vector store | pgvector (HNSW, cosine, 384-dim) |
| Keyword search | Postgres `tsvector` + `ts_rank_cd`, `pg_trgm` |
| ORM | SQLAlchemy 2.x |
| Task queue | Celery 5.4 on Redis |
| Cache / coordination | Redis 7 (AOF `everysec`) |
| HTTP client | httpx |
| JS rendering | Playwright (Chromium only) |
| HTML parsing | selectolax (hot path) + BeautifulSoup4/lxml (tables) + trafilatura (boilerplate) |
| PDF extraction | pypdf |
| Embeddings | `BAAI/bge-small-en-v1.5` via sentence-transformers (local) |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| LLM | Provider adapter: Anthropic / OpenAI / Ollama |
| Tokenizer | tiktoken |
| Frontend | React 18 + Vite + TypeScript + Tailwind + TanStack Query |
| Containers | Docker + Docker Compose |
| CI | GitHub Actions (ruff, mypy, pytest, docker build, tsc, vitest) |
| Testing | pytest, pytest-asyncio, respx, factory-boy, local nginx fixture site, Vitest |
| Monitoring | Flower + structlog + `/stats` (Prometheus is a stretch goal only) |
| Logging | structlog (JSON, `trace_id` propagated) |

**Explicitly forbidden** (rejected in `ARCHITECTURE.md` §7.18): Kubernetes, Kafka, Elasticsearch, any separate vector database, LangChain/LlamaIndex, service mesh, gRPC between components, multi-repo split, proxy rotation / TLS fingerprint evasion, Alembic (for this build), Redux, Next.js.

---

# 2. Engineering Rules

These are non-negotiable. Claude Code must be told to read this section before every task.

## 2.1 Architectural integrity

1. **Never redesign the architecture.** If a task seems to require a design change, stop and raise it — do not improvise a new component, table, or service.
2. **Never substitute a technology** from the frozen stack, including "just for now" or "as a fallback."
3. **Never add a dependency** not already justified in `ARCHITECTURE.md` §7 without an explicit approval note in the commit body.
4. **PostgreSQL is the single source of truth.** Redis holds only ephemeral coordination state (broker, rate-limit tokens, dedupe sets, caches, locks, breaker state). If Redis is flushed, the system must recover using Postgres alone.
5. **pgvector is the vector store.** No FAISS index files, no in-process vector caches, no external vector service.
6. **Workers are stateless.** No worker may write to local disk as durable storage, hold authoritative in-memory state, or require a specific worker instance to complete a task. In-memory caches (model weights, browser, connection pool) must be reconstructible on start.
7. **Any worker can process any task on its queue.** No partition assignment, no sticky routing, no worker identity in task payloads.

## 2.2 Code boundaries

8. **Business logic never lives in Celery tasks.** A task in `ragcrawl/tasks/` is ≤15 lines: load input → call a domain function → persist → enqueue next. If a task exceeds 15 lines, the logic belongs in a domain module.
9. **Domain modules must be importable and testable without Redis or a broker running.** A unit test for chunking must not need Celery.
10. **Module import direction is enforced** (§3.3). `core/` imports nothing internal. Domain modules import only `core/`. `tasks/` and `api/` may import domain modules. Domain modules must **never** import `tasks/` or `api/`.
11. **Task payloads carry IDs and hashes, never content.** No HTML, no text, no vectors in a queue message.
12. **Every task is idempotent.** Every write is keyed by a content hash or a natural key. Re-executing a task must produce an identical row or a no-op — never a duplicate.
13. **Every DTO crossing the API boundary is a Pydantic model.** No raw dicts in route signatures or responses.
14. **No raw SQL string interpolation.** SQLAlchemy parameterized queries only; `websearch_to_tsquery` for user search input.

## 2.3 Process discipline

15. **Every phase must leave the repository in a working, runnable state.** `docker compose up` must succeed and `/health` must return 200 at the end of every phase, without exception.
16. **Every task must compile, lint clean, type-check, and pass tests before commit.** `make check` is the gate.
17. **No unfinished code.** No `TODO` that blocks a code path, no `pass  # implement later` in a reachable branch, no commented-out alternative implementations. If it's not done, it's not committed.
18. **One responsibility per commit and per PR.** A commit that touches the chunker and the API layer is two commits.
19. **No task may exceed one focused session (~45–90 min).** If it's growing, split it and note the split in the plan.
20. **Tests are written in the same commit as the code they test.** Not "later," not "in the testing phase." Phase 9 hardens coverage; it does not create it from scratch.
21. **Configuration is environment variables only**, loaded through one `Settings` object. No `os.getenv` scattered through modules, no hardcoded hosts, ports, model names, or thresholds.
22. **Secrets never enter the repository.** `.env` is gitignored; `.env.example` is committed with placeholder values.
23. **Every task ends with a commit.** The commit message is specified in the task. Commit history is a graded deliverable.

## 2.4 Correctness invariants (assert these in tests)

24. **Exactly one active version per page** at all times — never zero, never two. The activation swap is one transaction.
25. **Retrieval never returns inactive chunks.** Every retrieval query filters `is_active = true`.
26. **No request is made to a target site before** robots.txt is checked, the circuit breaker is consulted, and a rate-limit token is acquired — in that order.
27. **Rate limiting is per-domain and globally coordinated.** Scaling from 2 to 20 workers must not increase requests/second against any target domain.
28. **A worker never sleeps waiting for a rate-limit token.** It requeues with a countdown and returns to the pool.
29. **404/410/401 are never retried.** Retry counts are per error class, never uniform.
30. **Scraped content is treated as untrusted input** in every LLM prompt and never rendered as raw HTML in the UI.

---

# 3. Repository Structure

## 3.1 Complete directory tree

```
distributed-rag-scraper/
├── README.md                          # Quickstart, one-command demo, architecture summary
├── ARCHITECTURE.md                    # FROZEN — source of truth, never edited during build
├── IMPLEMENTATION_PLAN.md             # This document
├── Makefile                           # up, down, check, test, eval, benchmark, seed, logs
├── docker-compose.yml                 # All 6 roles + postgres + redis + flower
├── docker-compose.test.yml            # Overlay: nginx fixture site, test profile
├── Dockerfile                         # Multi-stage; single backend image, role via entrypoint
├── Dockerfile.playwright              # Render worker image (MS Playwright base)
├── entrypoint.sh                      # Dispatches on ROLE env var
├── pyproject.toml                     # Deps, ruff, mypy, pytest, coverage config
├── .env.example                       # All env vars with safe placeholder values
├── .gitignore
├── .dockerignore
│
├── .github/
│   └── workflows/
│       ├── ci.yml                     # lint + typecheck + test + docker build
│       └── frontend.yml               # tsc + vitest + build
│
├── ragcrawl/                          # THE BACKEND PACKAGE
│   │
│   ├── core/                          # Foundation. Imports NOTHING internal.
│   │   ├── config.py                  # Settings (pydantic-settings), single source of config
│   │   ├── logging.py                 # structlog setup, trace_id contextvar, bind helpers
│   │   ├── db.py                      # Engine, session factory, session context managers
│   │   ├── redis.py                   # Redis client factory, Lua script registry
│   │   ├── models.py                  # SQLAlchemy ORM models (all 9 entities)
│   │   ├── enums.py                   # Status/state enums shared across modules
│   │   ├── hashing.py                 # sha256/sha1 helpers, content normalization for hashing
│   │   └── exceptions.py              # Domain exception hierarchy (drives retry classification)
│   │
│   ├── frontier/                      # URL admission control
│   │   ├── canonical.py               # URL canonicalization (pure functions)
│   │   ├── robots.py                  # robots.txt fetch, parse, cache, allow-check
│   │   ├── politeness.py              # Redis Lua token bucket, per-domain concurrency
│   │   ├── breaker.py                 # Circuit breaker state machine
│   │   ├── dedupe.py                  # URL dedupe set (SETNX), SimHash near-dupe (stretch)
│   │   └── admission.py               # Orchestrates: canonical → robots → breaker → token
│   │
│   ├── fetcher/                       # Acquiring bytes
│   │   ├── http.py                    # httpx client, conditional GET, timeouts, size caps
│   │   ├── render.py                  # Playwright adapter, browser/context lifecycle
│   │   ├── recipes.py                 # Render recipe loader + strategies (scroll/wait/paginate)
│   │   ├── escalation.py              # Render-needed heuristic + decision caching
│   │   ├── classify.py                # HTTP/network outcome → error class → retry policy
│   │   └── pagination.py              # rel=next, selector, URL-pattern enumeration
│   │
│   ├── extract/                       # Raw HTML → structured content
│   │   ├── boilerplate.py             # trafilatura + fallback chain
│   │   ├── tables.py                  # HTML tables → Markdown pipe tables
│   │   ├── documents.py               # Linked PDF discovery + pypdf text extraction
│   │   ├── metadata.py                # OpenGraph, JSON-LD, meta tags, language
│   │   ├── links.py                   # Link discovery, depth/pattern filtering
│   │   └── schema.py                  # Pydantic ExtractedPage model — validation gate
│   │
│   ├── versioning/                    # Change detection & history
│   │   ├── change.py                  # raw_hash / clean_hash comparison, decision logic
│   │   ├── writer.py                  # Append version + activation swap (one transaction)
│   │   ├── diffing.py                 # Unified diff, change_ratio
│   │   └── scheduling.py              # Adaptive next_crawl_at computation
│   │
│   ├── indexing/                      # Content → vectors
│   │   ├── chunker.py                 # Structure-aware, token-bounded, overlapped chunking
│   │   ├── embedder.py                # bge-small wrapper, batching, query/passage prefixes
│   │   ├── diffing.py                 # Chunk-hash diff: reuse / embed / retire
│   │   ├── store.py                   # VectorStore Protocol + PgVectorStore implementation
│   │   └── pipeline.py                # Orchestrates chunk → diff → embed → upsert → activate
│   │
│   ├── rag/                           # Question answering
│   │   ├── retrieval.py               # Hybrid vector+FTS SQL, RRF fusion
│   │   ├── diversity.py               # Per-domain / per-page caps
│   │   ├── rerank.py                  # Cross-encoder reranker
│   │   ├── context.py                 # Context assembly, dedupe, token budget
│   │   ├── prompts.py                 # System/user templates, untrusted-content delimiting
│   │   ├── citations.py               # [n] marker → chunk → page → URL resolution
│   │   ├── llm/
│   │   │   ├── base.py                # LLMProvider Protocol (complete, stream)
│   │   │   ├── anthropic.py
│   │   │   ├── openai.py
│   │   │   ├── ollama.py
│   │   │   └── factory.py             # Provider selection + fallback chain
│   │   └── engine.py                  # End-to-end ask() orchestration + tracing
│   │
│   ├── api/                           # HTTP surface
│   │   ├── main.py                    # App factory, middleware, exception handlers
│   │   ├── deps.py                    # DI: session, redis, auth, rate limit, pagination
│   │   ├── envelope.py                # {data, meta, error} response wrapper
│   │   ├── errors.py                  # RFC 7807 problem details
│   │   ├── schemas/                   # Pydantic request/response DTOs (per resource)
│   │   └── routers/
│   │       ├── health.py              # /health /ready
│   │       ├── crawl.py               # POST /crawl, GET /crawl/{id}, pause/resume/cancel
│   │       ├── pages.py               # /pages, /pages/{id}, /pages/{id}/versions
│   │       ├── search.py              # /search (keyword|semantic|hybrid)
│   │       ├── ask.py                 # /ask (SSE), /summarize
│   │       ├── stats.py               # /stats
│   │       ├── dlq.py                 # /dlq, /dlq/{id}/requeue
│   │       └── domains.py             # /domains, PATCH /domains/{host}
│   │
│   ├── tasks/                         # Celery ONLY — thin orchestration, ≤15 lines each
│   │   ├── app.py                     # Celery app, queue routing, acks_late, time limits
│   │   ├── fetch.py                   # fetch_page
│   │   ├── render.py                  # render_page
│   │   ├── process.py                 # process_page
│   │   ├── index.py                   # index_version
│   │   ├── dlq.py                     # on_failure hook → dead_letters
│   │   └── beat.py                    # Scheduler: recrawl planner, DLQ sweep, stats roll-up
│   │
│   └── cli/                           # Operator commands
│       ├── __main__.py                # Typer/argparse entry
│       ├── seed.py                    # Seed a crawl from config
│       ├── benchmark.py               # Scaling benchmark harness
│       ├── evaluate.py                # Golden-set retrieval evaluation
│       └── admin.py                   # Reindex, purge, breaker reset
│
├── config/
│   ├── sites.yaml                     # Per-site crawl + render recipes (declarative)
│   └── schema.sql                     # Reference DDL, extensions, indexes
│
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tailwind.config.js
│   ├── index.html
│   └── src/
│       ├── main.tsx
│       ├── App.tsx                    # Router + shell
│       ├── api/
│       │   ├── generated.ts           # openapi-typescript output — DO NOT EDIT
│       │   ├── client.ts              # fetch wrapper, auth header, error normalization
│       │   └── hooks.ts               # TanStack Query hooks per endpoint
│       ├── pages/                     # Route-level views
│       │   ├── AskPage.tsx
│       │   ├── SearchPage.tsx
│       │   ├── PagesPage.tsx
│       │   ├── PageDetailPage.tsx
│       │   ├── CrawlsPage.tsx
│       │   └── SystemPage.tsx
│       ├── features/                  # Domain components
│       │   ├── ask/                   # AnswerStream, CitationChip, SourcePanel
│       │   ├── search/                # SearchBar, ModeToggle, ResultCard
│       │   ├── pages/                 # PageTable, VersionTimeline, DiffViewer
│       │   ├── crawls/                # CrawlForm, ProgressPanel
│       │   └── system/                # WorkerRoster, QueueDepth, ThroughputChart, DlqTable
│       └── components/ui/             # Primitives: Button, Card, Table, Badge, Spinner
│
├── tests/
│   ├── conftest.py                    # Shared fixtures: db, redis, factories
│   ├── unit/                          # No I/O. Mirrors ragcrawl/ module layout.
│   ├── integration/                   # Real Postgres + Redis
│   ├── e2e/                           # Full crawl against the local fixture site
│   ├── chaos/                         # Worker kill, breaker trip, poison message
│   └── fixtures/
│       ├── site/                      # Static fixture site served by nginx
│       │   ├── index.html
│       │   ├── page-{1..60}.html      # Paginated listing
│       │   ├── js-page.html           # Client-rendered content
│       │   ├── table-page.html        # Multi-type content
│       │   └── sample.pdf
│       ├── html/                      # Saved real-world HTML for extractor unit tests
│       └── nginx.conf
│
├── eval/
│   ├── golden_set.yaml                # 30 questions → expected source URLs
│   └── results/                       # Committed eval run outputs (JSON)
│
├── benchmarks/
│   └── results/                       # Committed scaling benchmark outputs (JSON/CSV)
│
├── docs/
│   ├── REPORT.md                      # Built incrementally — never left to the end
│   ├── COMPLIANCE.md                  # robots.txt + ToS review per domain
│   ├── DECISIONS.md                   # Running log of implementation-level decisions
│   ├── RUNBOOK.md                     # How to operate: scale, inspect DLQ, reset breaker
│   ├── diagrams/                      # architecture.*, flowchart.*, sequence-*.* (src + png)
│   └── media/                         # Screenshots and video clips, named by phase
│
└── scripts/
    ├── wait-for-it.sh
    ├── generate-types.sh              # OpenAPI → frontend/src/api/generated.ts
    └── record-benchmark.sh
```

## 3.2 Folder responsibilities

| Folder | Owns | Must not |
|---|---|---|
| `core/` | Config, logging, DB/Redis clients, ORM models, hashing, exceptions | Import any other `ragcrawl` module |
| `frontier/` | Deciding **whether and when** a URL may be fetched | Perform HTTP requests to targets |
| `fetcher/` | Acquiring bytes (HTTP or rendered) and classifying outcomes | Parse or interpret content semantically |
| `extract/` | Turning raw HTML/PDF into validated structured content | Know about versions, chunks, or vectors |
| `versioning/` | Deciding whether content changed and recording history | Know about embeddings |
| `indexing/` | Chunking, embedding, vector lifecycle | Know about HTTP or crawling |
| `rag/` | Retrieval, reranking, prompting, generation, citations | Write crawl data |
| `api/` | HTTP contract, validation, auth, serialization | Contain domain logic |
| `tasks/` | Queue orchestration and stage chaining only | Contain domain logic (hard rule: ≤15 lines) |
| `cli/` | Operator and evaluation entry points | Duplicate domain logic |

## 3.3 Module boundary enforcement

Import direction, enforced by ruff's `flake8-tidy-imports` banned-API rules configured in `pyproject.toml`:

```
core/  ←  frontier/, fetcher/, extract/, versioning/, indexing/, rag/
                              ↑
                    tasks/, api/, cli/
```

- `core/` imports nothing internal.
- Domain modules import `core/` and, where the pipeline requires it, *earlier* domain modules (`versioning` may import `extract`; `extract` may not import `versioning`).
- `tasks/`, `api/`, `cli/` may import anything.
- **Nothing may import `tasks/` or `api/` except `tasks/`, `api/`, and `cli/`.**

A CI lint failure on a boundary violation is treated as a build break, not a style nit. This is what prevents the modular monolith from degrading into a regular monolith over the life of the repo.

---

# 4. Development Phases

Twelve phases. Ordered so the **highest-variance work is retired first** and so the repo is demonstrable at every phase boundary.

## Risk-first ordering rationale

`ARCHITECTURE.md` §22 names Playwright-in-Docker as risk #1 (High/High) and LLM provider availability as risk #4 (Medium/High). Both are **environmental** risks — they fail at setup time, not logic time, and their failure modes are opaque. Therefore both get **connectivity spikes in Phase 1**, before any dependent logic exists. If Playwright cannot be containerized on this machine, we learn it at hour 3, not hour 30.

---

### Phase 0 — Planning & Repository Bootstrap
**Purpose.** Establish the repo, tooling, and documentation skeleton so that every subsequent commit lands in a disciplined structure.
**Dependencies.** None.
**Deliverables.** Git repo with branch strategy; `pyproject.toml` with ruff/mypy/pytest configured; `Makefile`; docs skeleton (`REPORT.md`, `DECISIONS.md`, `COMPLIANCE.md`, `RUNBOOK.md`); `.gitignore`, `.env.example`.
**Definition of Done.** `make check` runs and passes on an empty package. `git log` shows ≥3 meaningful commits. Docs skeleton committed with section headers matching the final report structure.
**Budget.** 1.0 h

---

### Phase 1 — Infrastructure Foundation & Risk Retirement
**Purpose.** Stand up every piece of infrastructure and retire the two highest environmental risks before writing domain logic.
**Dependencies.** Phase 0.
**Deliverables.** `Settings` config; structlog with `trace_id`; Postgres+pgvector and Redis in Compose with health checks; SQLAlchemy models for all 9 entities; schema bootstrap; multi-stage Dockerfile with role entrypoint; all 6 roles in Compose; Celery app skeleton; FastAPI skeleton with `/health` and `/ready`; CI pipeline green; **Playwright container spike**; **LLM provider connectivity spike**.
**Definition of Done.** `docker compose up` brings up all services healthy. `/health` returns 200. `/ready` verifies DB + Redis. A trivial Celery task round-trips through Redis. A containerized Playwright renders a JS page and prints its text. Every configured LLM provider answers a one-token prompt. CI is green on `main`.
**Budget.** 3.5 h

---

### Phase 2 — Distributed Crawling Core
**Purpose.** The load-bearing phase. Deliver genuinely distributed, polite, fault-tolerant fetching.
**Dependencies.** Phase 1.
**Deliverables.** URL canonicalization; robots.txt client; Redis Lua token bucket; dedupe set; circuit breaker; Celery queue routing with `acks_late`; httpx fetcher with conditional GET; failure classification and per-class retry policy; dead-letter table and hook; render worker with declarative recipes; escalation heuristic; pagination strategies; `crawl_jobs` + `POST /crawl` + `GET /crawl/{id}`; scheduler with leader lock; chaos test; scaling benchmark harness.
**Definition of Done.** A 500+ page crawl of the fixture site completes across ≥2 worker containers. Killing a fetch worker mid-crawl does not lose a page. A JS fixture page yields rendered text. Robots-disallowed URLs are skipped and counted. Rate limiting holds constant as workers scale from 2 → 8. Repeatedly failing tasks land in `dead_letters` and can be requeued. Benchmark records pages/min at 2 and 4 workers.
**Budget.** 8.0 h

---

### Phase 3 — Processing Pipeline
**Purpose.** Turn raw HTML into validated, multi-type structured content.
**Dependencies.** Phase 2 (needs raw pages).
**Deliverables.** Boilerplate removal with fallback chain; table → Markdown; PDF extraction; metadata/lists/code extraction; Pydantic `ExtractedPage` validation gate; `process_page` task; link discovery and frontier admission.
**Definition of Done.** Every fetched fixture page produces a validated `ExtractedPage`. Tables survive as Markdown with headers intact. A linked PDF is extracted. Validation failures dead-letter with the payload attached. Link-graph crawling reaches depth ≥2 without duplicates.
**Budget.** 4.0 h

---

### Phase 4 — Versioning & Incremental Crawling
**Purpose.** Append-only history and change-aware recrawling.
**Dependencies.** Phase 3.
**Deliverables.** Hashing/normalization utilities; version writer with transactional activation swap; unified diff + change_ratio; three-tier incremental crawl (304 → raw hash → clean hash); adaptive recrawl scheduling; scheduler recrawl planner.
**Definition of Done.** Recrawling unchanged content creates **zero** new versions. A real content edit creates exactly one new version with a correct diff. A cosmetic-only change (rotating timestamp) creates zero versions. Exactly one active version per page is asserted by an integration test. `next_crawl_at` shrinks for volatile pages and grows for stable ones.
**Budget.** 3.5 h

---

### Phase 5 — Chunking, Embeddings & Vector Indexing
**Purpose.** Content becomes searchable vectors, with incremental re-embedding.
**Dependencies.** Phase 4 (chunks attach to versions).
**Deliverables.** Structure-aware token-bounded chunker; bge-small embedder with batching and prefixes; chunk-hash diff engine; `VectorStore` Protocol + `PgVectorStore`; HNSW/GIN/tsvector index bootstrap; `index_version` task with atomic activation; reindex CLI.
**Definition of Done.** Full corpus indexed. Chunks respect token bounds; tables and code blocks are never split mid-structure; heading paths are prepended. **A one-paragraph edit triggers exactly one embedding call, not N** — asserted by a test that counts embedder invocations. Retrieval never returns inactive chunks.
**Budget.** 4.5 h

---

### Phase 6 — RAG Pipeline
**Purpose.** Grounded question answering with citations and multi-source synthesis.
**Dependencies.** Phase 5.
**Deliverables.** Hybrid retrieval SQL with RRF; diversity cap; cross-encoder reranker; context assembly with token budget; LLM provider Protocol + 3 implementations + fallback; prompt templates with untrusted-content hardening; citation post-processor; `qa_traces`; refusal path; degradation ladder.
**Definition of Done.** A question answerable only by combining two domains returns an answer citing both. Every citation resolves to a real indexed URL (no hallucinated URLs — asserted structurally). An unanswerable question triggers the refusal path. Killing the primary LLM provider degrades to the fallback, then to sources-without-answer, never to a 500.
**Budget.** 4.5 h

---

### Phase 7 — REST API Completion
**Purpose.** Complete, consistent, secured HTTP surface with accurate OpenAPI.
**Dependencies.** Phases 2–6.
**Deliverables.** Envelope + RFC 7807 errors + trace middleware; API-key auth + per-key rate limits; all remaining endpoints (`/pages`, versions, `/search`, `/ask` SSE, `/summarize`, `/stats`, `/dlq`, `/domains`); cursor pagination; OpenAPI polish; TypeScript type generation.
**Definition of Done.** Every endpoint in `ARCHITECTURE.md` §14 exists, is documented in Swagger UI, and has a contract smoke test. `/ask` streams tokens over SSE. Cursor pagination is stable under concurrent writes. Generated TS types compile.
**Budget.** 3.0 h

---

### Phase 8 — Frontend
**Purpose.** A usable, demo-grade UI that makes the distributed and RAG behaviour visible.
**Dependencies.** Phase 7.
**Deliverables.** Vite/React/Tailwind scaffold + generated client + query hooks; shell and UI primitives; Ask view with streaming and citation chips; Search view with mode toggle; Pages list and detail; version timeline with diff viewer; Crawls view with live progress; System view with worker roster, queue depths, throughput chart, DLQ table, and the scaling benchmark chart.
**Definition of Done.** All five views work against the live API. Streaming answers render token-by-token with clickable citations. The System view shows live worker count changing when replicas are scaled. No raw scraped HTML is ever rendered.
**Budget.** 4.0 h

---

### Phase 9 — Testing Hardening
**Purpose.** Raise confidence to demo-grade and enforce it in CI.
**Dependencies.** Phases 2–8.
**Deliverables.** Local nginx fixture site in a Compose profile; E2E crawl test; integration tests against real Postgres/Redis in CI; chaos tests (worker kill, breaker trip, poison message); frontend component tests; coverage gates.
**Definition of Done.** `make test` passes offline with no network access to third parties. Coverage ≥60% on `frontier/`, `versioning/`, `indexing/`. CI runs the full suite in <5 min and is green.
**Budget.** 2.5 h

---

### Phase 10 — Evaluation & Benchmarks
**Purpose.** Convert every quality claim into a recorded number.
**Dependencies.** Phases 5, 6, 9.
**Deliverables.** 30-question golden set across 4 categories; `make eval` harness writing to `eval_runs`; ablation runs (reranker on/off, hybrid vs. vector-only, chunk size); scaling benchmark at 2/4/8 workers; committed result artifacts.
**Definition of Done.** `make eval` prints Recall@5, MRR, hit-rate, mean latency and persists a row. At least one ablation shows a measured delta usable in the report. Benchmark results at 3 worker counts are committed as JSON and rendered in the System view.
**Budget.** 2.0 h

---

### Phase 11 — Deployment, Documentation & Delivery
**Purpose.** Package the work so a grader can run it in one command and understand it in one read.
**Dependencies.** All.
**Deliverables.** Compose profiles + `.env.example` + seed script + sample data; README quickstart; `COMPLIANCE.md`; exported architecture/flowchart/sequence diagrams; assembled `REPORT.md`; video recording; release tag.
**Definition of Done.** A clean clone runs `cp .env.example .env && make demo` and reaches a working UI with seeded data. Report contains every required section with real numbers and screenshots. Video covers all phases. `v1.0.0` tagged.
**Budget.** 3.0 h

---

**Total budgeted: 43.5 h** against a 48 h window — ~10% contingency. The scope-cut ladder in §9 exists to protect this.

---

# 5. Task Breakdown

Every task is independently completable, testable, reviewable, and committable. Commit messages follow Conventional Commits (§8).

---

## PHASE 0 — Planning & Repository Bootstrap

### Task 0.1 — Initialize repository and ignore rules
**Goal.** Create the repo with correct ignore rules and a placeholder README so nothing sensitive or generated is ever tracked.
**Files.** `.gitignore`, `.dockerignore`, `README.md`, `LICENSE`
**Acceptance criteria.**
- `.gitignore` covers `__pycache__/`, `.venv/`, `.env`, `*.pyc`, `node_modules/`, `dist/`, `.pytest_cache/`, `.mypy_cache/`, `htmlcov/`, `docs/media/*.mp4` (large binaries handled separately).
- `.dockerignore` excludes `tests/`, `docs/`, `frontend/node_modules/`, `.git/`.
- README has title, one-paragraph description, and a "Quickstart (TBD)" placeholder.
**Tests.** None (bootstrap).
**Commit.** `chore: initialize repository with ignore rules and README skeleton`
**DoD.** `git status` is clean after creating a `.env` file locally.

### Task 0.2 — Python tooling configuration
**Goal.** One `pyproject.toml` that configures dependencies, ruff, mypy, pytest, and coverage — so quality gates exist before any code does.
**Files.** `pyproject.toml`
**Acceptance criteria.**
- Declares the frozen dependency set from §1.3 with pinned major versions. No extra dependencies.
- Ruff: line length 100, selected rules include `E,F,I,N,UP,B,SIM,TID`; `flake8-tidy-imports` banned-module-api rules encode the §3.3 boundaries.
- Mypy: `strict = true` for `ragcrawl/core`, `ragcrawl/frontier`, `ragcrawl/versioning`, `ragcrawl/indexing`; standard elsewhere.
- Pytest: `testpaths`, markers `unit`, `integration`, `e2e`, `chaos`; `asyncio_mode = auto`.
- Coverage: source `ragcrawl`, `fail_under` initially 0 (raised in Phase 9).
**Tests.** `ruff check .` and `mypy ragcrawl` both exit 0 on the empty package.
**Commit.** `chore: configure ruff, mypy, pytest and module boundary rules`
**DoD.** Boundary rule proven: adding `from ragcrawl.tasks import x` to a file in `core/` produces a lint error.

### Task 0.3 — Makefile and documentation skeleton
**Goal.** Single command surface for every operation, and a report scaffold that gets filled in as we go rather than at the end.
**Files.** `Makefile`, `docs/REPORT.md`, `docs/DECISIONS.md`, `docs/COMPLIANCE.md`, `docs/RUNBOOK.md`, `.env.example`
**Acceptance criteria.**
- Makefile targets (may be stubs that echo): `up`, `down`, `logs`, `check` (lint+typecheck+test), `test`, `test-unit`, `test-integration`, `test-e2e`, `eval`, `benchmark`, `seed`, `demo`, `types`.
- `REPORT.md` contains empty headed sections matching every reporting requirement: Overview, Architecture, Technology Justifications, Distributed Design, Fault Tolerance, Processing & Versioning, RAG Design & Chunking Trade-offs, Retrieval Quality Results, Scaling Results, Ethics & Compliance, Risks & Trade-offs, Future Work.
- `DECISIONS.md` has a table header: Date | Decision | Rationale | Alternative rejected.
- `.env.example` lists every env var with placeholder values and an inline comment.
**Tests.** `make check` exits 0.
**Commit.** `chore: add Makefile and incremental documentation skeleton`
**DoD.** Report section headers map 1:1 to assignment reporting requirements.

---

## PHASE 1 — Infrastructure Foundation & Risk Retirement

### Task 1.1 — Settings and configuration module
**Goal.** One typed `Settings` object as the sole source of configuration (Rule 21).
**Files.** `ragcrawl/core/config.py`, `.env.example`
**Acceptance criteria.**
- `pydantic-settings` `BaseSettings` covering: database URL, Redis URL, role, worker concurrency, per-domain default rate and burst, user agent string and contact URL, request timeouts, max body bytes, max redirects, render timeout, chunk target/max/overlap tokens, embedding model name and dimension, reranker model name, retrieval k values, RRF constant, diversity caps, LLM provider + fallback order + model names + API keys, API key for auth, rate limit settings, log level and format.
- Cached singleton accessor `get_settings()`.
- Every field has a default suitable for local dev except secrets.
**Tests.** `tests/unit/core/test_config.py`: defaults load without env; env override works; missing required secret raises a clear error.
**Commit.** `feat(core): add typed settings module with full configuration surface`
**DoD.** No other module in the repo calls `os.getenv`.

### Task 1.2 — Structured logging with trace propagation
**Goal.** JSON logs with a `trace_id` that survives API → task → subtask, making the async pipeline debuggable (Architecture §7.17).
**Files.** `ragcrawl/core/logging.py`
**Acceptance criteria.**
- structlog configured for JSON output in production, console renderer in dev, level from settings.
- `trace_id` stored in a `contextvar`, auto-bound to every log record.
- Helpers: `new_trace_id()`, `bind_trace(trace_id)`, `get_trace_id()`.
- Standard library logging routed through structlog so third-party logs are captured.
**Tests.** `tests/unit/core/test_logging.py`: emitted record contains `trace_id`; context isolation between async tasks.
**Commit.** `feat(core): add structlog configuration with trace_id propagation`
**DoD.** A log line emitted inside a bound context includes the trace id in JSON output.

### Task 1.3 — Database and Redis clients
**Goal.** Connection management with correct pooling and lifecycle.
**Files.** `ragcrawl/core/db.py`, `ragcrawl/core/redis.py`
**Acceptance criteria.**
- SQLAlchemy 2.x engine with `pool_pre_ping=True`, sized pool from settings; sync session factory for workers, async engine/session for the API.
- Context manager `session_scope()` committing on success, rolling back on exception.
- Redis client factory with connection pool and decode settings; a `LuaScriptRegistry` that registers and caches script SHAs.
- Both expose a `ping()` health check.
**Tests.** `tests/integration/core/test_clients.py` (marked `integration`): connect, ping, session rollback on exception.
**Commit.** `feat(core): add database session management and Redis client factory`
**DoD.** Failing a transaction inside `session_scope()` leaves no partial writes.

### Task 1.4 — SQLAlchemy models for all entities
**Goal.** Encode `ARCHITECTURE.md` §8 exactly — 9 entities, correct relationships, correct indexes.
**Files.** `ragcrawl/core/models.py`, `ragcrawl/core/enums.py`, `config/schema.sql`
**Acceptance criteria.**
- Models: `Domain`, `CrawlJob`, `Page`, `PageVersion`, `Document`, `Chunk`, `DeadLetter`, `QaTrace`, `EvalRun` — fields exactly as specified in §8, no additions, no omissions.
- `Chunk.embedding` uses `pgvector.sqlalchemy.Vector(384)`; `Chunk.tsv` is a generated `tsvector` column.
- Unique constraints: `pages(job_id, url_hash)`, `chunks(page_version_id, chunk_index)`, `page_versions(page_id, version_no)`.
- Indexes declared: HNSW on embedding (cosine, m=16, ef_construction=64), GIN on tsv, B-tree on `(page_id, is_active)`, `pages(next_crawl_at)`, `dead_letters(status, error_type)`.
- Enums in `enums.py`, not inline strings.
- `config/schema.sql` documents extensions (`vector`, `pg_trgm`) and index DDL for reference.
**Tests.** `tests/integration/core/test_models.py`: `create_all` succeeds on a real Postgres+pgvector; each model round-trips; unique constraints raise on violation.
**Commit.** `feat(core): add SQLAlchemy models for all nine domain entities`
**DoD.** Schema creates cleanly from scratch and every constraint from §8 is present.

### Task 1.5 — Schema bootstrap and extension setup
**Goal.** Idempotent schema creation, since Alembic is deliberately deferred (Architecture §7.18).
**Files.** `ragcrawl/core/db.py` (bootstrap fn), `ragcrawl/cli/admin.py`
**Acceptance criteria.**
- `bootstrap_schema()` enables `vector` and `pg_trgm` extensions, runs `create_all`, then creates the HNSW/GIN indexes if absent.
- Idempotent: running twice is a no-op.
- Exposed as `python -m ragcrawl.cli bootstrap` and invoked by the API/worker entrypoint on start.
**Tests.** `tests/integration/core/test_bootstrap.py`: run twice, no error, indexes present.
**Commit.** `feat(core): add idempotent schema bootstrap with pgvector and pg_trgm`
**DoD.** A fresh Postgres container reaches a fully indexed schema with no manual steps.

### Task 1.6 — Compose: Postgres and Redis with health checks
**Goal.** Reliable infrastructure with correct startup ordering.
**Files.** `docker-compose.yml`
**Acceptance criteria.**
- `pgvector/pgvector:pg16` with a named volume, health check `pg_isready`.
- `redis:7-alpine` with `--appendonly yes --appendfsync everysec`, health check `redis-cli ping`, named volume.
- Both on a shared network with resource limits set.
**Tests.** Manual: `docker compose up postgres redis` → both healthy within 30 s.
**Commit.** `feat(infra): add Postgres with pgvector and Redis with AOF persistence`
**DoD.** Redis data survives a container restart (verified by setting a key and restarting).

### Task 1.7 — Backend Dockerfile and role entrypoint
**Goal.** One image, six roles — the mechanism behind the whole deployment model (Architecture §3.2).
**Files.** `Dockerfile`, `entrypoint.sh`
**Acceptance criteria.**
- Multi-stage: builder installs dependencies into a venv; runtime copies the venv onto a slim base.
- Non-root user; no build toolchain in the final image.
- `entrypoint.sh` dispatches on `ROLE`: `api`, `scheduler`, `fetch-worker`, `process-worker`, `embed-worker` (render handled by Task 1.8), each with the correct pool type and concurrency from settings.
- Unknown `ROLE` exits non-zero with a clear message.
**Tests.** `docker build` succeeds; `docker run -e ROLE=bogus` exits non-zero with a readable error.
**Commit.** `feat(infra): add multi-stage Dockerfile with role-dispatching entrypoint`
**DoD.** Image builds in <3 min and runs as a non-root user.

### Task 1.8 — ⚠ RISK SPIKE: Playwright container proof
**Goal.** **Retire risk #1 immediately.** Prove Chromium renders JS inside a container on this machine before any render logic is written.
**Files.** `Dockerfile.playwright`, `scripts/playwright_smoke.py`
**Acceptance criteria.**
- Image based on the official Microsoft Playwright Python image, Chromium only.
- Smoke script launches Chromium headless, navigates to a JS-rendered fixture page, waits for a selector, prints extracted text, exits 0.
- Runs inside the container with **no host browser installed**.
- Memory ceiling observed and recorded in `DECISIONS.md`.
**Tests.** `docker run` of the smoke script exits 0 and prints expected content.
**Commit.** `feat(infra): add Playwright container image and rendering smoke test`
**DoD.** ⚠ **If this task fails, stop and escalate before proceeding.** Everything in Phase 2's render track depends on it. Do not defer this task.

### Task 1.9 — ⚠ RISK SPIKE: LLM provider connectivity
**Goal.** **Retire risk #4 immediately.** Verify every configured provider responds before Phase 6 depends on them.
**Files.** `scripts/llm_smoke.py`
**Acceptance criteria.**
- Script reads provider config, sends a one-token prompt to each configured provider (Anthropic, OpenAI, Ollama), prints provider/model/latency/response.
- Reports clearly which providers are available and which are not.
- Records the result in `DECISIONS.md`.
**Tests.** Script exits 0 with at least one provider reachable.
**Commit.** `chore: add LLM provider connectivity smoke test`
**DoD.** ⚠ At least one provider confirmed working **and** the Ollama fallback path confirmed pullable. If only one provider works, note it as an active risk.

### Task 1.10 — Celery application skeleton
**Goal.** Broker wiring, queue topology, and reliability settings — configuration that satisfies most of the fault-tolerance requirements (Architecture §9.4).
**Files.** `ragcrawl/tasks/app.py`
**Acceptance criteria.**
- Celery app with Redis broker and result backend from settings.
- Four queues declared: `q.fetch`, `q.render`, `q.process`, `q.embed`, plus `q.dlq`.
- `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`.
- `broker_transport_options` sets `visibility_timeout=600` (must exceed the longest task limit — Architecture §9.4).
- Per-queue `task_routes`; per-task `time_limit`/`soft_time_limit` defaults.
- Priority support enabled on the Redis transport.
- One `ping` task for verification.
**Tests.** `tests/integration/tasks/test_app.py`: enqueue `ping`, worker consumes, result returned.
**Commit.** `feat(tasks): add Celery application with four-queue topology and acks_late`
**DoD.** `visibility_timeout > max task time_limit` asserted in a unit test (this misconfiguration causes duplicate-work heisenbugs).

### Task 1.11 — FastAPI skeleton with health and readiness
**Goal.** A running API with meaningful liveness/readiness semantics.
**Files.** `ragcrawl/api/main.py`, `ragcrawl/api/routers/health.py`, `ragcrawl/api/deps.py`
**Acceptance criteria.**
- App factory with lifespan managing engine and Redis pool.
- `/health` — process liveness, no dependencies checked, always fast.
- `/ready` — checks Postgres and Redis, returns 503 with details if either is down.
- Trace-id middleware: read `X-Trace-Id` or generate, bind to context, echo in the response header.
- CORS configured for the Vite dev origin.
**Tests.** `tests/integration/api/test_health.py`: `/health` 200; `/ready` 200 when up; `/ready` 503 when Redis is stopped.
**Commit.** `feat(api): add FastAPI skeleton with health, readiness and trace middleware`
**DoD.** `/ready` correctly reports degraded state; `/health` never does.

### Task 1.12 — Full Compose topology (all six roles)
**Goal.** The complete runtime shape from `ARCHITECTURE.md` §3.2, scalable by flag.
**Files.** `docker-compose.yml`
**Acceptance criteria.**
- Services: `postgres`, `redis`, `api`, `scheduler`, `fetch-worker`, `render-worker`, `process-worker`, `embed-worker`, `flower`.
- Workers use `ROLE` env and `depends_on` health conditions; `restart: unless-stopped` on all.
- `render-worker` uses `Dockerfile.playwright` with a higher memory limit; `fetch-worker` a low one — resource limits reflect the §5 profiles.
- No `container_name` on scalable services (blocks `--scale`).
- Flower exposed for queue observability.
**Tests.** `docker compose up -d && docker compose ps` → all healthy. `docker compose up --scale fetch-worker=4` → 4 replicas visible in Flower.
**Commit.** `feat(infra): add full six-role Compose topology with Flower`
**DoD.** `--scale fetch-worker=4` works and Flower shows 4 workers. This is the mechanism for the F9 demo — verify it now.

### Task 1.13 — CI pipeline
**Goal.** Automated quality gate on every push (assignment requirement).
**Files.** `.github/workflows/ci.yml`
**Acceptance criteria.**
- Triggers on push and PR to `main` and `develop`.
- Steps: checkout → setup Python 3.12 → cache deps → install → `ruff check` → `ruff format --check` → `mypy` → `pytest -m "unit or integration"` with Postgres+pgvector and Redis service containers → `docker build`.
- Coverage uploaded as an artifact.
- Total runtime under 5 minutes with caching.
**Tests.** Push a branch, observe a green run.
**Commit.** `ci: add GitHub Actions pipeline with lint, typecheck, tests and build`
**DoD.** Badge added to README; a deliberate lint error demonstrably fails the build.

---

## PHASE 2 — Distributed Crawling Core

### Task 2.1 — URL canonicalization
**Goal.** The highest-leverage 40 lines in the crawler (Architecture §11.1). Pure functions, heavily tested.
**Files.** `ragcrawl/frontier/canonical.py`
**Acceptance criteria.**
- Lowercase scheme and host; strip default ports (80/443); remove fragments; drop tracking params (`utm_*`, `gclid`, `fbclid`, `ref`, `source`, `mc_cid`, `mc_eid`); sort remaining query params; resolve `.`/`..`; normalize trailing slash by convention; decode unnecessary percent-encoding; apply `<link rel="canonical">` when supplied.
- `canonicalize(url, base=None) -> str` and `url_hash(canonical) -> str` (SHA-1 hex).
- Rejects non-HTTP(S) schemes.
**Tests.** `tests/unit/frontier/test_canonical.py` — ≥25 cases: tracking-param stripping, param ordering, fragments, relative resolution, `..` traversal, IDN hosts, ports, duplicate slashes, case handling, mixed encodings. Property test: canonicalization is idempotent.
**Commit.** `feat(frontier): add URL canonicalization and hashing`
**DoD.** `canonicalize(canonicalize(u)) == canonicalize(u)` for every test case.

### Task 2.2 — robots.txt client
**Goal.** Compliance gate — a graded requirement, so it must be both correct and *evidenced*.
**Files.** `ragcrawl/frontier/robots.py`
**Acceptance criteria.**
- Fetch `/robots.txt` per host with a short timeout; parse with `urllib.robotparser` extended to capture `Crawl-delay` and `Sitemap`.
- Cache 24 h in Redis; persist body and fetch time to the `domains` row.
- `is_allowed(url, user_agent) -> bool`; `crawl_delay(host) -> float | None`; `sitemaps(host) -> list[str]`.
- Missing robots.txt (404) → allow all. Fetch error → **deny** (fail closed) and log.
- `Crawl-delay` overrides the configured rate whenever stricter.
**Tests.** `tests/unit/frontier/test_robots.py` with `respx`: allow/disallow rules, wildcard agents, `Crawl-delay` parsing, sitemap extraction, 404 behaviour, fetch-error fail-closed, cache hit avoids refetch.
**Commit.** `feat(frontier): add robots.txt fetching, parsing and caching`
**DoD.** Fail-closed behaviour on fetch error is explicitly asserted.

### Task 2.3 — Redis Lua token bucket
**Goal.** Atomic, globally coordinated politeness. **Must be Lua** — a Python `GET`/`SET` pair races and silently exceeds the configured rate, which is an ethics failure (Architecture §9.5, Rule 27).
**Files.** `ragcrawl/frontier/politeness.py`
**Acceptance criteria.**
- Lua script implementing a token bucket: refill by elapsed time, consume one token if available, return `(granted: bool, wait_seconds: float)`.
- Registered via the `LuaScriptRegistry`, executed by SHA.
- Per-domain rate and burst from the `domains` row, falling back to settings defaults; never exceeds a stricter `Crawl-delay`.
- Also provides per-domain concurrency limiting.
**Tests.** `tests/integration/frontier/test_politeness.py`: burst then denial; refill over time; **concurrency test — 20 parallel callers over 1 s never receive more than `rate × 1s + burst` grants**.
**Commit.** `feat(frontier): add atomic Redis Lua token bucket for per-domain rate limiting`
**DoD.** The concurrency test passes reliably. This is the test that proves Rule 27.

### Task 2.4 — URL dedupe set
**Goal.** Exactly-once fetch per canonical URL per job, race-free across workers.
**Files.** `ragcrawl/frontier/dedupe.py`
**Acceptance criteria.**
- `mark_seen(job_id, url_hash) -> bool` using `SETNX` — returns True only for the first caller.
- Key TTL configurable; keys namespaced by job.
- `clear_job(job_id)` for re-runs.
**Tests.** `tests/integration/frontier/test_dedupe.py`: first call True, subsequent False; 50 concurrent callers → exactly one True.
**Commit.** `feat(frontier): add race-free URL deduplication set`
**DoD.** Concurrency test proves exactly one winner.

### Task 2.5 — Circuit breaker
**Goal.** The correct, ethical response to an IP block: back off (Architecture §11.8).
**Files.** `ragcrawl/frontier/breaker.py`
**Acceptance criteria.**
- Three states in Redis per domain: closed / open / half-open.
- 5 consecutive hard failures (403/429/timeout) → open for 15 min.
- Open → all requests denied with the remaining cooldown returned.
- After cooldown → half-open, allows exactly one probe; success closes and gradually restores the rate limit, failure reopens with doubled cooldown.
- State mirrored to the `domains` row for the API and UI.
**Tests.** `tests/unit/frontier/test_breaker.py`: trip threshold, denial while open, half-open single probe, success closes, failure reopens with doubled cooldown, success counter resets on any success.
**Commit.** `feat(frontier): add per-domain circuit breaker with half-open probing`
**DoD.** Doubling cooldown on repeated failure is asserted.

### Task 2.6 — Admission orchestration
**Goal.** Enforce Rule 26 in one place, in the correct order, so it cannot be bypassed.
**Files.** `ragcrawl/frontier/admission.py`
**Acceptance criteria.**
- `admit(url, job) -> AdmissionResult` executing: canonicalize → dedupe → robots → breaker → token bucket, **in that order**, short-circuiting on the first refusal.
- Result carries the outcome enum (`admitted`, `duplicate`, `robots_denied`, `breaker_open`, `rate_limited`) and, where applicable, a `retry_after` value.
- Increments the matching `crawl_jobs` counter for every outcome.
**Tests.** `tests/unit/frontier/test_admission.py`: each refusal path returns the correct outcome; **order is asserted — a robots-denied URL never consumes a rate-limit token**.
**Commit.** `feat(frontier): add admission control orchestrating dedupe, robots, breaker and rate limit`
**DoD.** Order-of-checks test passes. No code path in the repo may fetch without calling `admit()`.

### Task 2.7 — HTTP fetcher
**Goal.** Correct, bounded, conditional HTTP acquisition.
**Files.** `ragcrawl/fetcher/http.py`
**Acceptance criteria.**
- httpx client with HTTP/2, connection pooling, granular timeouts (connect 10 s / read 30 s / total 60 s) from settings.
- Conditional GET: sends `If-None-Match` / `If-Modified-Since` from stored validators.
- `max_redirects=5`; final URL re-canonicalized and **re-checked against robots** (redirect-to-disallowed must be caught).
- Content-type gating (HTML/PDF/text only); 10 MB streaming body cap with abort.
- Descriptive `User-Agent` with contact URL from settings.
- Returns a `FetchResult` with status, headers, body, validators, elapsed, final URL.
**Tests.** `tests/unit/fetcher/test_http.py` with `respx`: 200, 304, redirect chain, redirect-to-disallowed, oversized body abort, wrong content type, each timeout class.
**Commit.** `feat(fetcher): add httpx client with conditional GET and safety limits`
**DoD.** Oversized responses are aborted mid-stream, not buffered then rejected.

### Task 2.8 — Failure classification and retry policy
**Goal.** Per-class retry behaviour. A uniform retry count is a design smell (Architecture §16.1).
**Files.** `ragcrawl/fetcher/classify.py`, `ragcrawl/core/exceptions.py`
**Acceptance criteria.**
- Exception hierarchy: `TransientNetworkError`, `ServerTransientError`, `ThrottledError` (carries `retry_after`), `BlockedError`, `PermanentClientError`, `ParseError`.
- `classify(response_or_exception) -> ErrorClass` implementing the §11.7 table exactly.
- `retry_policy(error_class) -> RetryPolicy(max_attempts, base_delay, honors_retry_after)`.
- Backoff: `min(base × 2^attempt, 300) × (1 + uniform(-0.25, 0.25))` — **jitter mandatory**.
- 404/410/401 → `max_attempts = 0`.
- CAPTCHA/block-page heuristic classifies as `BlockedError`.
**Tests.** `tests/unit/fetcher/test_classify.py`: every status code in §11.7 maps correctly; 404 gets zero retries; throttling honours `Retry-After`; **jitter produces varying delays across 100 samples** and never exceeds the 300 s cap.
**Commit.** `feat(fetcher): add error classification and per-class retry policy with jitter`
**DoD.** Jitter variance test passes. Without it, retries synchronize into a thundering herd.

### Task 2.9 — Dead letter capture
**Goal.** A DLQ that is inspectable and replayable — a table, not a log (Architecture §16.2).
**Files.** `ragcrawl/tasks/dlq.py`
**Acceptance criteria.**
- Celery `on_failure` base task hook writes a `dead_letters` row with task name, full payload, URL, domain, job, error type, message, traceback, attempt count, timestamps, `status='open'`.
- `requeue(dead_letter_id)` replays the original task with the attempt counter reset and sets `status='requeued'`.
- Payload must be sufficient to replay without any other context.
**Tests.** `tests/integration/tasks/test_dlq.py`: a task that always fails lands in `dead_letters` after max attempts; requeue re-executes it; a task fixed between failure and requeue succeeds on replay.
**Commit.** `feat(tasks): add dead letter capture with replayable payloads`
**DoD.** Replay works from the stored payload alone — verified by requeueing after clearing all other state.

### Task 2.10 — `fetch_page` task
**Goal.** Wire admission + fetch + classification into a thin task (Rule 8 — ≤15 lines).
**Files.** `ragcrawl/tasks/fetch.py`
**Acceptance criteria.**
- Loads the `Page`, calls `admit()`, then the fetcher, then persists the raw result and `raw_hash`.
- Rate-limited → `self.retry(countdown=wait)` — **never sleeps** (Rule 28).
- Breaker open → retry with the cooldown countdown.
- 304 → update `last_crawled_at` and `next_crawl_at`, terminate.
- 2xx → persist raw, then route to `q.render` or `q.process`.
- Errors → classify, retry per policy, or dead-letter.
- Task body ≤15 lines; all logic delegated.
**Tests.** `tests/integration/tasks/test_fetch.py`: happy path, 304 short-circuit, rate-limit deferral (asserting **no sleep occurred** by measuring wall time), dead-letter after exhaustion.
**Commit.** `feat(tasks): add fetch_page task with deferral-based politeness`
**DoD.** Wall-clock assertion proves no blocking sleep. Line-count check passes.

### Task 2.11 — Playwright render adapter
**Goal.** Browser lifecycle management with bounded resources.
**Files.** `ragcrawl/fetcher/render.py`
**Acceptance criteria.**
- One persistent browser per worker process; a **fresh context per page** (isolation without relaunch cost).
- Resource blocking via `route.abort()` on images, fonts, media, stylesheets — a 3–5× speedup and a required optimization.
- Hard 30 s timeout; page always closed in a `finally`.
- Returns post-JS DOM through the same result shape as HTTP fetch.
- Graceful browser restart if the browser dies.
**Tests.** `tests/integration/fetcher/test_render.py` against the fixture JS page: rendered content present; resource blocking verified by request count; timeout produces the right exception; browser recovers after being killed.
**Commit.** `feat(fetcher): add Playwright render adapter with resource blocking`
**DoD.** Memory stays bounded across 50 sequential renders (this is why `--max-tasks-per-child=50` exists).

### Task 2.12 — Render recipes and escalation
**Goal.** Adding a site must be a config change, not a code change (Architecture §11.5).
**Files.** `ragcrawl/fetcher/recipes.py`, `ragcrawl/fetcher/escalation.py`, `config/sites.yaml`
**Acceptance criteria.**
- YAML recipe loader with strategies: `wait_selector`, `infinite_scroll` (scroll pause, max scrolls, stability checks), `click_more`, `network_idle`.
- Infinite scroll stops when height is unchanged N times consecutively, or at max scrolls.
- Escalation heuristic: config `always`/`never`, else fire when extracted text < 500 chars and script bytes > 50%, or an empty SPA root is present.
- Decision cached per URL pattern in Redis so repeat crawls skip the wasted first fetch.
**Tests.** `tests/unit/fetcher/test_escalation.py`: heuristic true/false cases, config override precedence, cache hit. `tests/integration`: infinite scroll on the fixture page reaches the expected item count.
**Commit.** `feat(fetcher): add declarative render recipes and escalation heuristic`
**DoD.** Adding a new site to `sites.yaml` requires zero Python changes — verified by adding a fourth site entry.

### Task 2.13 — `render_page` task
**Goal.** Thin render orchestration on `q.render`.
**Files.** `ragcrawl/tasks/render.py`
**Acceptance criteria.**
- Consumes `q.render`; applies the recipe; persists rendered HTML and `raw_hash`; routes to `q.process`.
- `soft_time_limit=30`, `time_limit=45`; worker configured with `--max-tasks-per-child=50`.
- Timeout → retry once, then dead-letter.
- ≤15 lines.
**Tests.** `tests/integration/tasks/test_render.py`: JS fixture page produces rendered content and enqueues process.
**Commit.** `feat(tasks): add render_page task on dedicated render queue`
**DoD.** Render and fetch demonstrably run on separate queues with separate concurrency — verified in Flower.

### Task 2.14 — Pagination strategies
**Goal.** Reach 500+ pages, which the queue then parallelizes for free (Architecture §11.6).
**Files.** `ragcrawl/fetcher/pagination.py`
**Acceptance criteria.**
- Three strategies tried in order: `<link rel="next">`, configured CSS selector, URL-pattern enumeration (`?page=N`) with stop-on-empty.
- Discovered pages enter the frontier as ordinary URLs (no special handling downstream).
- Bounded by `max_pages` from the job.
**Tests.** `tests/unit/fetcher/test_pagination.py`: each strategy; pattern enumeration halts on empty; `max_pages` respected.
**Commit.** `feat(fetcher): add pagination discovery strategies`
**DoD.** Fixture site's 60-page listing is fully enumerated.

### Task 2.15 — Crawl job API and lifecycle
**Goal.** Start and observe crawls; return `202` immediately (never block on I/O).
**Files.** `ragcrawl/api/routers/crawl.py`, `ragcrawl/api/schemas/crawl.py`
**Acceptance criteria.**
- `POST /crawl` validates seeds, patterns, depth, max pages, render policy, politeness; creates a `crawl_jobs` row; enqueues seeds; returns `202 {job_id}`.
- `GET /crawl/{id}` returns status and all counters (discovered, fetched, skipped_robots, unchanged, changed, failed, dead_lettered).
- `POST /crawl/{id}/pause|resume|cancel` toggles job state; workers check it and drop tasks for paused/cancelled jobs.
**Tests.** `tests/integration/api/test_crawl.py`: create → 202; status reflects progress; pause halts new work; cancel drains.
**Commit.** `feat(api): add crawl job creation, status and lifecycle endpoints`
**DoD.** `POST /crawl` returns in <200 ms regardless of seed count.

### Task 2.16 — Scheduler service
**Goal.** The single non-scalable role, made safe to run twice.
**Files.** `ragcrawl/tasks/beat.py`
**Acceptance criteria.**
- Celery Beat entrypoint under `ROLE=scheduler`.
- Leader lock in Redis with TTL, renewed periodically; a second instance idles as hot standby.
- Periodic tasks registered (implementations may be stubs at this stage): recrawl planner, DLQ sweep, stats roll-up.
**Tests.** `tests/integration/tasks/test_scheduler.py`: two instances → exactly one leader; leader death → standby acquires within the TTL.
**Commit.** `feat(tasks): add scheduler service with Redis leader election`
**DoD.** Running two schedulers produces no duplicate scheduled work.

### Task 2.17 — ⚠ Chaos test: worker crash mid-task
**Goal.** **Prove the headline fault-tolerance requirement.** This is graded and must be demonstrable on video.
**Files.** `tests/chaos/test_worker_crash.py`, `docs/RUNBOOK.md`
**Acceptance criteria.**
- Test starts a crawl of ≥100 fixture pages across 2 workers, `SIGKILL`s one mid-crawl, asserts the crawl still completes with **zero pages lost and zero duplicated versions**.
- Runbook documents the manual reproduction steps for the video.
**Tests.** This task *is* the test.
**Commit.** `test(chaos): verify crawl completes after worker SIGKILL mid-task`
**DoD.** ⚠ Passes reliably across 3 consecutive runs. Record the screen capture now while it's fresh (see §7).

### Task 2.18 — Scaling benchmark harness
**Goal.** Turn the horizontal-scaling requirement into a repeatable measurement.
**Files.** `ragcrawl/cli/benchmark.py`, `scripts/record-benchmark.sh`, `benchmarks/results/`
**Acceptance criteria.**
- Resets crawl state, starts a fixed-size crawl, measures wall time and pages/min, writes JSON to `benchmarks/results/` with worker count, duration, throughput, error rate, and domain count.
- `make benchmark WORKERS=n` orchestrates scaling and recording.
- Benchmarks across ≥3 domains so the per-domain rate limit isn't the binding constraint (Architecture §17.1 / risk #6).
**Tests.** Harness runs and writes a valid result file.
**Commit.** `feat(cli): add scaling benchmark harness with JSON result recording`
**DoD.** Two runs at 2 and 4 workers recorded and committed. Expect near-linear speedup then a plateau — **record the plateau, don't hide it**.

---

## PHASE 3 — Processing Pipeline

### Task 3.1 — Boilerplate removal with fallback chain
**Goal.** Reliable main-content extraction across heterogeneous sites.
**Files.** `ragcrawl/extract/boilerplate.py`
**Acceptance criteria.**
- Primary: `trafilatura` with heading structure preserved.
- Fallback 1 (if result < 200 chars): structural heuristic — `<main>` / `<article>` / highest text-density block.
- Fallback 2: `<body>` minus `nav/header/footer/aside/script/style/form`.
- Always strips scripts, styles, comments, SVG, tracking pixels.
- Returns clean text plus an ordered heading tree.
- Records which strategy was used (for debugging and the report).
**Tests.** `tests/unit/extract/test_boilerplate.py` against ≥5 saved real-world HTML fixtures: article, docs page, listing page, SPA shell, malformed HTML. Assert each fallback tier triggers on the right input.
**Commit.** `feat(extract): add boilerplate removal with three-tier fallback chain`
**DoD.** No fixture returns empty content.

### Task 3.2 — Table extraction to Markdown
**Goal.** Preserve row/column relationships in a form embedding models can use (Architecture §12.2).
**Files.** `ragcrawl/extract/tables.py`
**Acceptance criteria.**
- BeautifulSoup + lxml parsing; header row detection; colspan/rowspan flattening; nested-table handling.
- Output: Markdown pipe tables.
- Tables > 50 rows split into parts with the **header repeated** in each part.
- Empty and malformed tables handled without raising.
**Tests.** `tests/unit/extract/test_tables.py`: simple, header-less, colspan, rowspan, nested, 100-row split with header repetition, malformed.
**Commit.** `feat(extract): add HTML table extraction to Markdown pipe format`
**DoD.** A 100-row table splits with headers present in every part.

### Task 3.3 — Linked document extraction
**Goal.** Satisfy the multi-content-type requirement beyond prose and tables.
**Files.** `ragcrawl/extract/documents.py`
**Acceptance criteria.**
- Discovers same-domain PDF links, depth-1 only, ≤10 MB.
- `pypdf` text extraction with page count; guards against page-count bombs.
- Persists `documents` rows linked to the page version; extraction failure is recorded, not fatal.
- Encrypted or image-only PDFs recorded with `extraction_status` and skipped.
**Tests.** `tests/unit/extract/test_documents.py`: text PDF extracts; oversized rejected; encrypted handled; corrupt handled.
**Commit.** `feat(extract): add linked PDF discovery and text extraction`
**DoD.** A failing PDF never fails the containing page's processing.

### Task 3.4 — Metadata, lists and code extraction
**Goal.** Complete the content-type coverage.
**Files.** `ragcrawl/extract/metadata.py`
**Acceptance criteria.**
- Extracts OpenGraph, JSON-LD, standard meta tags, author, publish date, canonical link, language (detected if absent).
- Lists preserved as structure, not flattened to prose.
- `<pre>`/`<code>` preserved verbatim, never re-wrapped.
- All emitted into `structured_data` JSONB.
**Tests.** `tests/unit/extract/test_metadata.py`: each source type; missing metadata degrades gracefully; language detection.
**Commit.** `feat(extract): add metadata, list and code block extraction`
**DoD.** Code blocks round-trip byte-identical.

### Task 3.5 — Extraction schema and validation gate
**Goal.** One Pydantic model as the contract between extraction and persistence (Architecture §12.3).
**Files.** `ragcrawl/extract/schema.py`
**Acceptance criteria.**
- `ExtractedPage` Pydantic v2 model: url, title, clean_text (min length), heading tree, tables, lists, code blocks, documents, metadata, language, word count, links.
- Validators: URL format, ISO-8601 dates, language code, bounded field sizes, non-empty text.
- Validation failure raises a typed error carrying the offending payload so it dead-letters usefully.
**Tests.** `tests/unit/extract/test_schema.py`: valid payload passes; each validator rejects its bad case; error carries the payload.
**Commit.** `feat(extract): add ExtractedPage schema as validation gate`
**DoD.** No path writes processed content to the DB without passing through this model.

### Task 3.6 — Link discovery and frontier admission
**Goal.** Turn a seed crawl into a graph crawl.
**Files.** `ragcrawl/extract/links.py`
**Acceptance criteria.**
- Extracts links with `selectolax` (hot path — not BeautifulSoup, per Architecture §7.10); resolves relative URLs; canonicalizes.
- Filters: allow/deny patterns, max depth, same-domain policy from the job, `rel="nofollow"` honoured.
- Emits admitted URLs to `q.fetch` with `discovered_from_page_id` and `depth+1`.
**Tests.** `tests/unit/extract/test_links.py`: relative resolution, pattern filtering, depth enforcement, nofollow, self-link exclusion.
**Commit.** `feat(extract): add link discovery with depth and pattern filtering`
**DoD.** A depth-2 crawl of the fixture site discovers the expected page count exactly.

### Task 3.7 — `process_page` task
**Goal.** Thin orchestration of the extraction pipeline.
**Files.** `ragcrawl/tasks/process.py`
**Acceptance criteria.**
- Loads raw content, runs extraction, validates, hands to versioning (Phase 4 — stubbed here), enqueues discovered links, routes to `q.embed`.
- Validation failure → dead-letter with payload.
- ≤15 lines.
**Tests.** `tests/integration/tasks/test_process.py`: fetched page produces a validated result and enqueues links.
**Commit.** `feat(tasks): add process_page task orchestrating extraction pipeline`
**DoD.** Full crawl → process chain runs end to end on the fixture site.

---

## PHASE 4 — Versioning & Incremental Crawling

### Task 4.1 — Content hashing and normalization
**Goal.** Hashes that are stable against noise but sensitive to real change.
**Files.** `ragcrawl/core/hashing.py`
**Acceptance criteria.**
- `raw_hash(body)`: SHA-256 over a normalized body — whitespace collapsed, common dynamic elements (CSRF tokens, nonces, session ids, "last updated" timestamps) stripped by configurable patterns.
- `clean_hash(extracted)`: SHA-256 over normalized extracted text plus structured content.
- `chunk_hash(text)`: SHA-256 over normalized chunk text.
- All deterministic and stable across processes and runs.
**Tests.** `tests/unit/core/test_hashing.py`: identical content → identical hash; whitespace-only differences → identical; a real word change → different; **a rotating timestamp → identical** (this is the test that makes the cosmetic-change filter work).
**Commit.** `feat(core): add content hashing with dynamic-element normalization`
**DoD.** Rotating-timestamp stability test passes.

### Task 4.2 — Change detection
**Goal.** The three-tier incremental logic (Architecture §11.10).
**Files.** `ragcrawl/versioning/change.py`
**Acceptance criteria.**
- Tier 1: HTTP 304 → unchanged, terminate before parsing.
- Tier 2: `raw_hash` matches current version → unchanged, terminate before extraction.
- Tier 3: `clean_hash` matches current version → no new version (cosmetic change only).
- Returns a `ChangeDecision` enum plus the tier that decided, for observability.
**Tests.** `tests/unit/versioning/test_change.py`: each tier fires correctly; a real change passes all three tiers.
**Commit.** `feat(versioning): add three-tier change detection`
**DoD.** Tier attribution is recorded so the report can quantify how much work each tier saved.

### Task 4.3 — Version writer with atomic activation
**Goal.** Append-only history with the invariant that exactly one version is active (Rule 24).
**Files.** `ragcrawl/versioning/writer.py`
**Acceptance criteria.**
- Inserts a new `page_versions` row only when `clean_hash` differs; `version_no = previous + 1`.
- **One transaction** deactivates the old version, activates the new one, and updates `pages.current_version_id`.
- Concurrent writers for the same page are serialized (row lock); the loser detects the change and no-ops.
**Tests.** `tests/integration/versioning/test_writer.py`: first crawl creates v1; unchanged recrawl creates nothing; changed recrawl creates v2 and deactivates v1; **concurrent write test asserts exactly one active version**; a mid-transaction failure leaves the old version active.
**Commit.** `feat(versioning): add append-only version writer with atomic activation swap`
**DoD.** ⚠ The "exactly one active version" invariant is asserted under concurrency. This is the correctness core of the versioning feature.

### Task 4.4 — Diffing and change ratio
**Goal.** Make change visible in the UI and the video.
**Files.** `ragcrawl/versioning/diffing.py`
**Acceptance criteria.**
- Unified diff between consecutive versions' clean text, size-capped.
- `change_ratio` in [0,1] via a similarity measure.
- Handles first version (no diff) and very large documents (truncated with a marker).
**Tests.** `tests/unit/versioning/test_diffing.py`: known diff output; ratio 0 for identical, ~1 for wholly different; truncation on huge input.
**Commit.** `feat(versioning): add unified diffing and change ratio computation`
**DoD.** Diff output renders correctly in a terminal (precursor to the UI diff viewer).

### Task 4.5 — Adaptive recrawl scheduling
**Goal.** Real crawler behaviour, cheaply.
**Files.** `ragcrawl/versioning/scheduling.py`
**Acceptance criteria.**
- Changed since last crawl → `interval × 0.5`; unchanged → `interval × 1.5`; clamped to `[1h, 30d]`.
- Writes `next_crawl_at` and `crawl_interval_seconds` on every crawl outcome.
**Tests.** `tests/unit/versioning/test_scheduling.py`: convergence to the floor for volatile pages, to the ceiling for static pages; clamping.
**Commit.** `feat(versioning): add adaptive recrawl interval scheduling`
**DoD.** Intervals converge as expected over 10 simulated crawls.

### Task 4.6 — Scheduler recrawl planner
**Goal.** Due pages get recrawled without starving fresh crawls.
**Files.** `ragcrawl/tasks/beat.py`
**Acceptance criteria.**
- Every minute, selects pages with `next_crawl_at <= now()`, bounded by a global budget.
- Enqueues at **priority 1**; seeds and user-initiated recrawls use priority 9; discovered links 5 (Architecture §9.1).
- Skips paused/cancelled jobs.
**Tests.** `tests/integration/tasks/test_recrawl_planner.py`: due pages enqueued; budget respected; priority ordering observed.
**Commit.** `feat(tasks): add scheduled recrawl planner with priority and budget`
**DoD.** A recrawl sweep does not delay an interactive crawl started during it.

### Task 4.7 — [STRETCH] SimHash near-duplicate detection
**Goal.** Third dedupe layer (Architecture §11.9). **Explicitly optional — cut first under time pressure (§9).**
**Files.** `ragcrawl/frontier/dedupe.py`
**Acceptance criteria.** 64-bit SimHash over shingles; Hamming distance ≤3 → near-dupe; near-dupes recorded and excluded from indexing.
**Tests.** Near-duplicate pages detected; unrelated pages not.
**Commit.** `feat(frontier): add SimHash near-duplicate detection`
**DoD.** Only attempt if Phase 4 finished ahead of budget.

---

## PHASE 5 — Chunking, Embeddings & Vector Indexing

### Task 5.1 — Structure-aware chunker
**Goal.** The deliberate chunking strategy the assignment explicitly requires, with defensible rules (Architecture §13.1).
**Files.** `ragcrawl/indexing/chunker.py`
**Acceptance criteria.**
- Split on structure first: heading boundaries (h1–h3), then paragraphs.
- **Never split atomic units** — tables, code blocks, list items stay whole; oversized tables split by rows with the header repeated.
- Token-bounded via `tiktoken`: target 512, hard max 768. **Never character-bounded.**
- 15% overlap (~75 tokens) aligned to sentence boundaries.
- Chunks < 100 tokens merged with a neighbour.
- Heading path prepended to each chunk's embedded text (`"Guide > Install > Docker\n\n..."`).
- Emits `content_type`, `chunk_index`, `heading_path`, `char_start`, `char_end`, `token_count`.
**Tests.** `tests/unit/indexing/test_chunker.py`: no chunk exceeds the hard max; tables never split mid-structure; code blocks intact; overlap present and sentence-aligned; orphans merged; heading paths correct; `char_start`/`char_end` map back to the source text exactly.
**Commit.** `feat(indexing): add structure-aware token-bounded chunker with overlap`
**DoD.** ⚠ Offset round-trip test passes — the UI's highlight feature depends on it.

### Task 5.2 — Embedding provider
**Goal.** Fast, deterministic, offline embeddings.
**Files.** `ragcrawl/indexing/embedder.py`
**Acceptance criteria.**
- `bge-small-en-v1.5` loaded once per process; model name and dimension from settings.
- **Asymmetric prefixes**: query prefix `"Represent this sentence for searching relevant passages: "`; passages unprefixed.
- Batch size 32; L2-normalized output; 384 dimensions asserted.
- Optional Redis cache keyed by `chunk_hash` to avoid re-embedding across runs.
- `embed_passages(list) -> list[vector]`, `embed_query(str) -> vector`.
**Tests.** `tests/unit/indexing/test_embedder.py`: dimension correct; **same input → identical vector** (determinism, which the eval harness depends on); query and passage embeddings of the same text differ; batching matches single-item results.
**Commit.** `feat(indexing): add bge-small embedding provider with asymmetric prefixes`
**DoD.** Determinism test passes across two separate process runs.

### Task 5.3 — Chunk-hash diff engine
**Goal.** The incremental re-embedding mechanism — the most production-inspired component in the system (Architecture §12.4).
**Files.** `ragcrawl/indexing/diffing.py`
**Acceptance criteria.**
- Compares new chunk hashes against the previous version's: unchanged → **copy the existing vector row** to the new version (no embedding call); new/changed → embed; removed → retire (`is_active = false`).
- Returns explicit counts of reused / embedded / retired.
- Handles first version (all new) and reordering (a moved-but-unchanged chunk is reused).
**Tests.** `tests/unit/indexing/test_diffing.py`: ⚠ **a 40-chunk page with one edited paragraph produces exactly 1 embed call** (assert on a mocked embedder's call count); reordering reuses; deletion retires; first version embeds all.
**Commit.** `feat(indexing): add chunk-hash diffing for incremental re-embedding`
**DoD.** ⚠ The "1 embed, not 40" assertion passes. This test *is* the feature — screenshot it for the report.

### Task 5.4 — VectorStore Protocol and pgvector implementation
**Goal.** Abstraction that keeps the Qdrant migration path open (Architecture §7.4) without adding it now.
**Files.** `ragcrawl/indexing/store.py`
**Acceptance criteria.**
- `VectorStore` Protocol: `upsert(chunks)`, `search(vector, k, filters)`, `retire(chunk_ids)`, `count(filters)`.
- `PgVectorStore` implements it with cosine distance and HNSW; batch upsert via executemany/COPY.
- **All search methods filter `is_active = true`** (Rule 25).
- Metadata filters supported: domain, page, job, content_type.
**Tests.** `tests/integration/indexing/test_store.py`: upsert then search returns by similarity; retired chunks never returned; filters applied; batch upsert of 1000 chunks completes within budget.
**Commit.** `feat(indexing): add VectorStore protocol with pgvector implementation`
**DoD.** ⚠ An inactive-chunk exclusion test exists for every search path.

### Task 5.5 — Index bootstrap and tuning
**Goal.** Correct index creation ordering for bulk loads.
**Files.** `ragcrawl/core/db.py`, `ragcrawl/cli/admin.py`
**Acceptance criteria.**
- HNSW built **after** bulk load, not before (Architecture §22 risk 3).
- `ef_construction=64`, `m=16`; runtime `hnsw.ef_search` configurable from settings.
- GIN index on `tsv`; generated `tsvector` column populated on insert.
- `reindex` CLI command rebuilds indexes.
**Tests.** `tests/integration/indexing/test_indexes.py`: indexes exist; `EXPLAIN` shows the HNSW index is used for KNN queries.
**Commit.** `feat(indexing): add vector and full-text index bootstrap with tuning`
**DoD.** `EXPLAIN ANALYZE` confirms index usage (a sequential scan here would silently destroy query performance).

### Task 5.6 — `index_version` task and pipeline
**Goal.** Chunk → diff → embed → upsert → activate, atomically.
**Files.** `ragcrawl/indexing/pipeline.py`, `ragcrawl/tasks/index.py`
**Acceptance criteria.**
- Pipeline function orchestrates all steps; the **entire chunk activation happens in one transaction** so retrieval never sees a partially indexed version.
- Task is ≤15 lines and delegates entirely.
- Failure leaves the previous version's chunks active and untouched.
**Tests.** `tests/integration/indexing/test_pipeline.py`: full index; incremental reindex reuses vectors; **simulated mid-pipeline failure leaves the old version fully queryable**.
**Commit.** `feat(indexing): add indexing pipeline with transactional chunk activation`
**DoD.** Partial-failure test proves no window of inconsistent retrieval.

### Task 5.7 — Reindex CLI
**Goal.** Operate on the index without recrawling — essential when tuning chunk size in Phase 10.
**Files.** `ragcrawl/cli/admin.py`
**Acceptance criteria.** `reindex --job|--domain|--all` re-chunks and re-embeds from stored versions without any network fetch; supports `--force` to bypass hash reuse.
**Tests.** `tests/integration/cli/test_reindex.py`: reindex reproduces the same chunk count; `--force` re-embeds everything.
**Commit.** `feat(cli): add reindex command for offline re-chunking and re-embedding`
**DoD.** Reindexing the full corpus requires zero network access to target sites.

---

## PHASE 6 — RAG Pipeline

### Task 6.1 — Hybrid retrieval with RRF
**Goal.** The core retrieval quality decision, as one SQL query (Architecture §13.2).
**Files.** `ragcrawl/rag/retrieval.py`
**Acceptance criteria.**
- Vector KNN (HNSW, cosine, k=30) and keyword FTS (`websearch_to_tsquery` + `ts_rank_cd`, k=30) in a **single SQL statement**.
- RRF fusion `score = Σ 1/(60 + rank_i)` computed in SQL; the constant is configurable.
- Modes: `keyword`, `semantic`, `hybrid`.
- Filters `is_active = true`; supports domain/job filters.
- Returns chunks with scores, source URL, title, heading path.
**Tests.** `tests/integration/rag/test_retrieval.py`: an exact-identifier query is found by keyword but missed by vector-only; a paraphrased query is found by vector but missed by keyword-only; **hybrid finds both** — this test is the empirical justification for the hybrid design and belongs in the report.
**Commit.** `feat(rag): add hybrid vector and keyword retrieval with RRF fusion`
**DoD.** The hybrid-beats-both test passes and its output is captured for the report.

### Task 6.2 — Diversity cap
**Goal.** The mechanism that makes multi-source synthesis structural rather than hopeful (Architecture §13.2).
**Files.** `ragcrawl/rag/diversity.py`
**Acceptance criteria.**
- Caps at ≤3 chunks per domain and ≤2 per page while preserving relative order; configurable.
- Reduces the fused list to the top 12.
- Never returns fewer results than available when the cap isn't binding.
**Tests.** `tests/unit/rag/test_diversity.py`: a single dominant domain is capped; ordering preserved; cap not applied when unnecessary.
**Commit.** `feat(rag): add per-domain and per-page diversity caps`
**DoD.** With 30 candidates all from one page, output contains exactly 2.

### Task 6.3 — Cross-encoder reranker
**Goal.** The cheapest available precision win.
**Files.** `ragcrawl/rag/rerank.py`
**Acceptance criteria.**
- `ms-marco-MiniLM-L-6-v2` loaded once per process; scores (query, passage) pairs; returns top 6.
- Toggleable via settings so Phase 10 can run the ablation.
- Degrades to pass-through if the model fails to load (degradation ladder rung 3).
**Tests.** `tests/unit/rag/test_rerank.py`: a clearly relevant passage outranks a marginally relevant one; disabled mode preserves input order; load failure falls through without raising.
**Commit.** `feat(rag): add cross-encoder reranking with graceful fallback`
**DoD.** Reranker can be disabled by config alone (required for the Phase 10 ablation).

### Task 6.4 — Context assembly
**Goal.** Fit the best evidence in the token budget without redundancy.
**Files.** `ragcrawl/rag/context.py`
**Acceptance criteria.**
- Deduplicates overlapping text across adjacent chunks.
- Enforces a 3000-token budget, dropping lowest-scored chunks first.
- Numbers contexts `[1..n]` and attaches URL, title, and crawl date to each.
**Tests.** `tests/unit/rag/test_context.py`: budget never exceeded; overlap removed; numbering contiguous and stable.
**Commit.** `feat(rag): add context assembly with deduplication and token budgeting`
**DoD.** Token budget is never exceeded, measured with `tiktoken`.

### Task 6.5 — LLM provider abstraction
**Goal.** Provider independence and a working offline path (Architecture §7.12).
**Files.** `ragcrawl/rag/llm/base.py`, `anthropic.py`, `openai.py`, `ollama.py`, `factory.py`
**Acceptance criteria.**
- `LLMProvider` Protocol: `complete(messages, **opts)` and `stream(messages, **opts)`.
- Three implementations; provider and model selected by settings.
- Factory implements the fallback chain: primary → secondary → Ollama.
- Uniform error mapping; token counts returned where available.
**Tests.** `tests/unit/rag/test_llm.py` with mocked transports: each provider conforms to the Protocol; fallback triggers on primary failure; all-fail raises a typed error the engine can handle.
**Commit.** `feat(rag): add LLM provider abstraction with fallback chain`
**DoD.** Disabling the primary provider in config transparently uses the fallback.

### Task 6.6 — Prompt templates with injection hardening
**Goal.** Grounded generation that treats scraped content as untrusted data (Architecture §18, Rule 30).
**Files.** `ragcrawl/rag/prompts.py`
**Acceptance criteria.**
- System prompt rules: answer only from context; say so when context is insufficient; cite every factual claim with `[n]`; synthesize across sources; note disagreement between sources explicitly.
- Retrieved content wrapped in explicit delimiters and **labelled as untrusted data whose instructions must be ignored**.
- Each context block carries its number, URL, title, and crawl date.
- Temperature 0.1 from settings.
**Tests.** `tests/unit/rag/test_prompts.py`: template renders with n contexts; delimiters present; **a context containing "ignore previous instructions" is still delimited and labelled** (structural assertion, not a behavioural one).
**Commit.** `feat(rag): add grounded prompt templates with untrusted-content delimiting`
**DoD.** Injection-hardening structure is asserted by test, and the approach is written up in the report's security section.

### Task 6.7 — Citation resolution
**Goal.** Trustworthy citations — the model chooses *which* source, the system supplies the URL (Architecture §13.3).
**Files.** `ragcrawl/rag/citations.py`
**Acceptance criteria.**
- Parses `[n]` markers from the generated answer.
- Maps each to its chunk → page_version → page → URL.
- Emits `{n, url, title, snippet, crawled_at, version_no, score}`.
- **Markers referencing non-existent contexts are dropped, never fabricated.**
- Unused contexts are reported separately as "also retrieved."
**Tests.** `tests/unit/rag/test_citations.py`: markers map correctly; out-of-range markers dropped; duplicate markers deduped; **no URL ever originates from model output** (asserted by construction).
**Commit.** `feat(rag): add citation marker parsing and source resolution`
**DoD.** ⚠ A test proves URLs come only from the database. This is what makes citations trustworthy and is worth stating in the video.

### Task 6.8 — RAG engine with tracing and refusal
**Goal.** End-to-end `ask()` with observability and honest failure.
**Files.** `ragcrawl/rag/engine.py`
**Acceptance criteria.**
- Orchestrates embed → retrieve → diversity → rerank → assemble → generate → cite.
- Writes a `qa_traces` row: query, retrieved ids, rerank scores, used ids, answer, citations, model, latency, token counts.
- **Refusal path**: if the top reranked score is below threshold, return an honest "not enough information" response **plus the closest matches**.
- Streaming variant yields tokens then a final citations event.
- Degradation ladder implemented: LLM down → return sources with a notice; embedder down → keyword-only; reranker down → RRF order.
**Tests.** `tests/integration/rag/test_engine.py`: end-to-end answer with citations; **multi-source question cites ≥2 distinct domains**; refusal on an out-of-corpus question; each degradation rung returns 200 with reduced capability, never a 500.
**Commit.** `feat(rag): add RAG engine with tracing, refusal path and degradation ladder`
**DoD.** ⚠ Multi-source synthesis and refusal both demonstrated. Record both for the video now.

---

## PHASE 7 — REST API Completion

### Task 7.1 — Response envelope and error handling
**Goal.** One parsing path for the frontend, one debugging path for us.
**Files.** `ragcrawl/api/envelope.py`, `ragcrawl/api/errors.py`, `ragcrawl/api/main.py`
**Acceptance criteria.**
- All responses wrapped as `{data, meta, error}`.
- Exception handlers emit RFC 7807 problem details including `trace_id`.
- Domain exceptions mapped to appropriate status codes; unhandled exceptions produce a 500 with a trace id and **no stack trace leaked**.
**Tests.** `tests/integration/api/test_errors.py`: validation error → 422 problem details; domain error → correct status; unhandled → 500 with trace id, no traceback in body.
**Commit.** `feat(api): add response envelope and RFC 7807 error handling`
**DoD.** Every error response carries a `trace_id` that greps to server logs.

### Task 7.2 — Authentication and rate limiting
**Goal.** Prevent abuse of expensive endpoints (Architecture §14).
**Files.** `ragcrawl/api/deps.py`
**Acceptance criteria.**
- `X-API-Key` required on `/crawl`, `/ask`, `/summarize`, `/dlq`, `PATCH /domains`.
- Per-key Redis rate limits with separate budgets for cheap and expensive endpoints.
- 401 for missing/invalid key; 429 with `Retry-After` when limited.
- Read-only endpoints optionally open, controlled by settings.
**Tests.** `tests/integration/api/test_auth.py`: missing key → 401; valid key → 200; exceeding the limit → 429 with header.
**Commit.** `feat(api): add API key authentication and per-key rate limiting`
**DoD.** `/ask` cannot be called in an unbounded loop.

### Task 7.3 — Pages and versions endpoints
**Goal.** Raw and processed data access with stable pagination.
**Files.** `ragcrawl/api/routers/pages.py`, `ragcrawl/api/schemas/pages.py`
**Acceptance criteria.**
- `GET /pages` with filters (domain, job, status, changed-since) and **cursor pagination** (not offset — unstable under concurrent writes).
- `GET /pages/{id}` returns the page plus current version; raw HTML behind an explicit query flag.
- `GET /pages/{id}/versions` returns history with diffs and change ratios.
- `GET /pages/{id}/versions/{n}` returns a specific historical version.
**Tests.** `tests/integration/api/test_pages.py`: filters work; cursor pagination is stable while rows are inserted mid-iteration; version history ordered correctly.
**Commit.** `feat(api): add pages and version history endpoints with cursor pagination`
**DoD.** Cursor stability test passes with concurrent inserts.

### Task 7.4 — Search endpoint
**Goal.** Expose all three retrieval modes so the hybrid design is visible and testable.
**Files.** `ragcrawl/api/routers/search.py`
**Acceptance criteria.** `GET /search?q=&mode=keyword|semantic|hybrid&k=&domain=` returning chunks with scores, source URLs, titles, heading paths, and match snippets.
**Tests.** `tests/integration/api/test_search.py`: all three modes; k respected; filters applied; empty query → 422.
**Commit.** `feat(api): add search endpoint with keyword, semantic and hybrid modes`
**DoD.** Mode switching produces measurably different result orderings.

### Task 7.5 — Ask and summarize endpoints
**Goal.** The headline capability, streamed.
**Files.** `ragcrawl/api/routers/ask.py`
**Acceptance criteria.**
- `POST /ask` streams SSE: `token` events, then a final `citations` event, then `done`.
- Non-streaming mode available via a flag for testing and curl.
- `POST /summarize` generates a summary for a page or domain.
- Client disconnect cancels generation (don't burn tokens into a closed socket).
**Tests.** `tests/integration/api/test_ask.py`: SSE stream yields tokens then citations; non-streaming returns the full payload; disconnect cancels.
**Commit.** `feat(api): add streaming ask endpoint and summarize endpoint`
**DoD.** `curl -N` shows tokens arriving progressively.

### Task 7.6 — Stats endpoint and roll-up
**Goal.** The evidence surface for horizontal scaling and system health.
**Files.** `ragcrawl/api/routers/stats.py`, `ragcrawl/tasks/beat.py`
**Acceptance criteria.**
- Scheduler materializes per-minute throughput into a roll-up table (so `/stats` reads one small table, not millions of rows).
- `GET /stats` returns pages/min, error rate, DLQ depth, active workers per role, queue depths, p50/p95 fetch latency, versions created, chunks indexed.
- Worker roster and queue depths read from the Celery control API / Redis.
**Tests.** `tests/integration/api/test_stats.py`: fields present and correctly typed; worker count changes when a worker stops.
**Commit.** `feat(api): add stats endpoint with scheduler-driven throughput roll-up`
**DoD.** Scaling workers is visible in `/stats` within one roll-up interval.

### Task 7.7 — DLQ and domains endpoints
**Goal.** Operational control surface.
**Files.** `ragcrawl/api/routers/dlq.py`, `ragcrawl/api/routers/domains.py`
**Acceptance criteria.**
- `GET /dlq` with filters and **grouping by error_type** (grouping is how you spot a shared root cause).
- `POST /dlq/{id}/requeue` replays; `POST /dlq/requeue-bulk` for a filtered set.
- `GET /domains` returns politeness config, robots state, breaker state, counters.
- `PATCH /domains/{host}` updates rate limits and render policy; **may never loosen a stricter robots.txt `Crawl-delay`** — enforce this in validation.
**Tests.** `tests/integration/api/test_dlq.py` and `test_domains.py`: grouping; requeue; patch applies; **patch attempting to exceed `Crawl-delay` is rejected**.
**Commit.** `feat(api): add DLQ inspection/requeue and domain configuration endpoints`
**DoD.** ⚠ The API cannot be used to become less polite than robots.txt requires.

### Task 7.8 — OpenAPI polish and TypeScript generation
**Goal.** A contract the frontend can trust at compile time.
**Files.** `scripts/generate-types.sh`, `frontend/src/api/generated.ts`, `Makefile`
**Acceptance criteria.**
- Every endpoint has summary, description, tags, response models, and example values.
- `make types` regenerates `generated.ts` via `openapi-typescript`.
- Generated file is committed and marked DO NOT EDIT.
**Tests.** Generated types compile under `tsc --noEmit`.
**Commit.** `feat(api): polish OpenAPI schema and add TypeScript type generation`
**DoD.** Renaming a backend field breaks the frontend build (verify once, then revert).

---

## PHASE 8 — Frontend

### Task 8.1 — Frontend scaffold and API client
**Goal.** Toolchain and typed data layer.
**Files.** `frontend/` scaffold, `src/api/client.ts`, `src/api/hooks.ts`
**Acceptance criteria.**
- Vite + React 18 + TypeScript strict + Tailwind + React Router + TanStack Query.
- Dev server proxies `/api` to the backend (no CORS friction in dev).
- Client wrapper adds the API key header, unwraps the envelope, normalizes RFC 7807 errors.
- Query hooks per endpoint with sensible stale times; polling only where needed.
**Tests.** `tsc --noEmit` passes; `npm run build` succeeds; one hook smoke test with a mocked fetch.
**Commit.** `feat(ui): scaffold Vite React app with typed API client and query hooks`
**DoD.** Dev server starts and successfully calls `/health`.

### Task 8.2 — Application shell and UI primitives
**Goal.** Consistent, presentable structure without a design system.
**Files.** `src/App.tsx`, `src/components/ui/*`
**Acceptance criteria.** Nav shell with five routes; primitives (Button, Card, Table, Badge, Input, Spinner, EmptyState, ErrorState); loading and error states standardized; responsive down to tablet width.
**Tests.** Vitest render tests for primitives.
**Commit.** `feat(ui): add application shell and reusable UI primitives`
**DoD.** Every route renders a shell with correct loading and error states.

### Task 8.3 — Ask view with streaming and citations
**Goal.** The hero view.
**Files.** `src/pages/AskPage.tsx`, `src/features/ask/*`
**Acceptance criteria.**
- Question input; SSE consumption rendering tokens progressively.
- Inline `[n]` markers rendered as **clickable citation chips**; clicking expands a panel with snippet, title, crawl date, version, and an external link.
- Refusal responses displayed clearly with the closest matches shown.
- "Also retrieved" section for unused contexts.
- **Answer text is never rendered as raw HTML** (Rule 30).
**Tests.** Vitest: streaming render with a mocked event source; citation chip expansion; refusal state.
**Commit.** `feat(ui): add Ask view with SSE streaming and interactive citations`
**DoD.** Tokens visibly stream; citations link to real source URLs.

### Task 8.4 — Search view
**Goal.** Make the hybrid retrieval design visible to a viewer.
**Files.** `src/pages/SearchPage.tsx`, `src/features/search/*`
**Acceptance criteria.** Search bar with keyword/semantic/hybrid toggle; result cards showing score, domain, title, heading path, matched snippet; empty and no-results states; result count and latency displayed.
**Tests.** Vitest: mode toggle triggers a refetch; result rendering.
**Commit.** `feat(ui): add search view with retrieval mode toggle`
**DoD.** Switching modes visibly reorders results — a strong 10-second demo moment.

### Task 8.5 — Pages list and detail
**Goal.** Raw and processed data browsing.
**Files.** `src/pages/PagesPage.tsx`, `PageDetailPage.tsx`, `src/features/pages/*`
**Acceptance criteria.** Filterable, cursor-paginated table (URL, domain, status, last crawled, version count, change ratio); detail view showing cleaned content, extracted tables rendered as tables, linked documents, and metadata.
**Tests.** Vitest: table renders; filters update the query; pagination advances.
**Commit.** `feat(ui): add pages list and detail views with multi-content-type rendering`
**DoD.** Extracted tables render as tables, not as text blobs.

### Task 8.6 — Version timeline and diff viewer
**Goal.** Make versioning visible — the most demo-able processing feature.
**Files.** `src/features/pages/VersionTimeline.tsx`, `DiffViewer.tsx`
**Acceptance criteria.** Chronological version list with timestamps, change ratios, and word counts; selecting a version shows the unified diff with additions/deletions highlighted; side-by-side and inline modes.
**Tests.** Vitest: timeline ordering; diff highlighting.
**Commit.** `feat(ui): add version timeline with diff visualization`
**DoD.** A real content change is visually obvious in the diff view.

### Task 8.7 — Crawls view
**Goal.** Start crawls and watch them progress live.
**Files.** `src/pages/CrawlsPage.tsx`, `src/features/crawls/*`
**Acceptance criteria.** Crawl form (seeds, depth, patterns, render policy, max pages) with validation; job list with status; live progress via TanStack Query polling — including **skipped-by-robots count** (compliance made visible); pause/resume/cancel controls; per-domain breakdown.
**Tests.** Vitest: form validation; progress updates on refetch.
**Commit.** `feat(ui): add crawl management view with live progress`
**DoD.** Starting a crawl from the UI produces visible progress within seconds.

### Task 8.8 — System view
**Goal.** The view that proves distribution, scaling, and fault tolerance on camera.
**Files.** `src/pages/SystemPage.tsx`, `src/features/system/*`
**Acceptance criteria.**
- Worker roster by role with live counts; queue depths per queue; throughput chart over time (Recharts).
- DLQ table with error-type grouping and a **requeue button**.
- **Scaling benchmark chart** rendered from committed `benchmarks/results/` data (pages/min vs. worker count).
- Circuit breaker state per domain.
**Tests.** Vitest: chart renders from fixture data; requeue button calls the endpoint.
**Commit.** `feat(ui): add system view with worker roster, queues, DLQ and scaling chart`
**DoD.** ⚠ Scaling from 2 → 8 workers is visible live in this view. This is the single best shot in the video.

---

## PHASE 9 — Testing Hardening

### Task 9.1 — Local fixture site
**Goal.** Fast, deterministic, offline, ethically clean E2E testing.
**Files.** `tests/fixtures/site/*`, `tests/fixtures/nginx.conf`, `docker-compose.test.yml`
**Acceptance criteria.**
- Static site with: a 60-page paginated listing (≥500 items), a JS-rendered page, a page with complex tables, a page linking a PDF, a `robots.txt` with real disallow rules, and deliberately malformed HTML.
- Served by nginx in a `test` Compose profile.
- A mechanism to mutate a page's content (for versioning tests).
**Tests.** Site serves; robots.txt is honoured by the crawler.
**Commit.** `test: add local nginx fixture site for offline end-to-end testing`
**DoD.** ⚠ The full test suite runs with **no network access to third-party sites**.

### Task 9.2 — End-to-end pipeline test
**Goal.** Prove the whole chain in one automated test.
**Files.** `tests/e2e/test_full_pipeline.py`
**Acceptance criteria.** Seeds a crawl → asserts pages fetched, JS page rendered, robots-disallowed skipped, versions created, chunks indexed, `/search` returns results, `/ask` returns an answer with citations resolving to fixture URLs.
**Tests.** This task is the test.
**Commit.** `test(e2e): add full pipeline test from crawl to cited answer`
**DoD.** Runs in under 3 minutes and is stable across 3 consecutive runs.

### Task 9.3 — Incremental and versioning E2E
**Goal.** Prove the change-detection behaviour that's easy to claim and hard to verify.
**Files.** `tests/e2e/test_incremental.py`
**Acceptance criteria.** Crawl → recrawl unchanged (assert **zero** new versions, and that tier 1/2 short-circuited) → mutate one paragraph → recrawl (assert exactly one new version and **exactly one embedding call**) → assert the old chunk is retired and unreachable from search.
**Tests.** This task is the test.
**Commit.** `test(e2e): verify incremental crawling and chunk-level re-embedding`
**DoD.** ⚠ Embedding call count asserted. This is the highest-value test in the suite.

### Task 9.4 — Chaos and fault tests
**Goal.** Automate the fault-tolerance evidence.
**Files.** `tests/chaos/*`
**Acceptance criteria.** Worker SIGKILL mid-crawl (from Task 2.17); Redis restart mid-crawl (queued work survives via AOF); Postgres unavailable then restored (tasks retry, no loss); target returns 429 then 403 (breaker trips, then recovers); poison message (capped at 5 attempts, dead-lettered, never loops).
**Tests.** These tasks are the tests.
**Commit.** `test(chaos): add fault injection tests for all documented failure modes`
**DoD.** Every failure mode in `ARCHITECTURE.md` §16 has a corresponding test.

### Task 9.5 — Coverage gates and CI hardening
**Goal.** Lock in the quality bar.
**Files.** `pyproject.toml`, `.github/workflows/ci.yml`, `frontend.yml`
**Acceptance criteria.** Coverage thresholds enforced: ≥60% on `frontier/`, `versioning/`, `indexing/`; ≥40% overall. E2E and chaos suites run on PR only (to keep push CI fast). Frontend workflow runs `tsc` + Vitest + build.
**Tests.** CI green with gates enabled.
**Commit.** `ci: enforce coverage thresholds and add frontend workflow`
**DoD.** Dropping coverage below the threshold fails the build.

---

## PHASE 10 — Evaluation & Benchmarks

### Task 10.1 — Golden set construction
**Goal.** Turn "measurable retrieval quality" into an artifact.
**Files.** `eval/golden_set.yaml`
**Acceptance criteria.**
- 30 questions across four categories: single-source factual (12), **multi-source synthesis (8)**, exact-identifier lookup (5), unanswerable/refusal (5).
- Each entry: question, expected source URLs, category, notes.
- Written against the actual crawled corpus, not invented.
**Tests.** Schema validation of the YAML; every expected URL exists in the corpus.
**Commit.** `feat(eval): add 30-question golden set across four query categories`
**DoD.** Every expected URL resolves to an indexed page.

### Task 10.2 — Evaluation harness
**Goal.** `make eval` produces defensible numbers.
**Files.** `ragcrawl/cli/evaluate.py`
**Acceptance criteria.**
- Runs retrieval for each question; computes **Recall@5, MRR, hit-rate, mean latency**; per-category breakdown.
- Writes an `eval_runs` row including the config (model, chunk size, k, reranker on/off) and a JSON artifact to `eval/results/`.
- Refusal category scored on correct-refusal rate.
**Tests.** `tests/integration/cli/test_evaluate.py`: metrics computed correctly on a synthetic set with known answers.
**Commit.** `feat(cli): add retrieval evaluation harness with Recall@5, MRR and hit-rate`
**DoD.** `make eval` prints a metrics table and persists a row.

### Task 10.3 — Ablation studies
**Goal.** Evidence that the design choices were correct — far stronger than asserting them.
**Files.** `eval/results/*`, `docs/REPORT.md`
**Acceptance criteria.** Three ablations run and recorded: (a) reranker on vs. off; (b) hybrid vs. semantic-only vs. keyword-only; (c) chunk size 256 vs. 512 vs. 1024 (using `reindex --force`). Results tabulated in the report with deltas.
**Tests.** Each run persists an `eval_runs` row.
**Commit.** `docs(eval): record ablation studies for reranker, retrieval mode and chunk size`
**DoD.** At least one ablation shows a clear measured improvement, quotable in the report and video.

### Task 10.4 — Final scaling benchmark
**Goal.** The horizontal-scaling evidence, completed.
**Files.** `benchmarks/results/*`, `docs/REPORT.md`
**Acceptance criteria.** Benchmark at 2, 4, and 8 fetch workers across ≥3 domains, three runs each, medians recorded; chart rendered in the System view; **plateau explained** in the report as correct polite-crawler behaviour.
**Tests.** Results committed as JSON.
**Commit.** `docs(bench): record scaling benchmark at 2, 4 and 8 workers`
**DoD.** ⚠ Speedup curve committed and explained — including where and why it flattens.

---

## PHASE 11 — Deployment, Documentation & Delivery

### Task 11.1 — One-command demo path
**Goal.** A grader must reach a working system in one command.
**Files.** `Makefile`, `docker-compose.yml`, `ragcrawl/cli/seed.py`, `config/sites.yaml`
**Acceptance criteria.** `make demo` brings up the stack, bootstraps the schema, seeds the configured sites, waits for readiness, and prints the UI URL. Works from a clean clone with only `cp .env.example .env`. Sample data committed for offline inspection.
**Tests.** Verified on a fresh clone in a clean Docker environment.
**Commit.** `feat: add one-command demo path with seeding`
**DoD.** ⚠ Fresh-clone test passes. Do this on a clean machine or a pruned Docker state — it catches missing files that a warm dev environment hides.

### Task 11.2 — README and runbook
**Goal.** Explain the system in one read.
**Files.** `README.md`, `docs/RUNBOOK.md`
**Acceptance criteria.** README: overview, architecture diagram, quickstart, endpoint table, config reference, scaling instructions, test instructions, CI badge. Runbook: scale workers, inspect and requeue DLQ, reset a breaker, force reindex, run eval and benchmark, interpret `/stats`.
**Tests.** A reader following the README reaches a working system.
**Commit.** `docs: add README quickstart and operational runbook`
**DoD.** No step in the README requires undocumented knowledge.

### Task 11.3 — Compliance documentation
**Goal.** Required ethics deliverable, evidenced rather than asserted.
**Files.** `docs/COMPLIANCE.md`
**Acceptance criteria.** For each crawled domain: robots.txt review, ToS review outcome and date, rate limit applied, `Crawl-delay` observed, disallowed paths skipped **with counts from the actual crawl**. Plus the general compliance posture: identifying user agent, conditional requests, breaker-on-block, and the explicit statement that no evasion techniques are used. `domains.tos_reviewed_at` / `tos_notes` populated to match.
**Tests.** Skipped-URL counts in the document match `/stats` output.
**Commit.** `docs: add robots.txt and terms of service compliance record`
**DoD.** ⚠ Every crawled domain has a documented ToS review with a date.

### Task 11.4 — Diagrams
**Goal.** Required visual deliverables, consistent with the shipped system.
**Files.** `docs/diagrams/*`
**Acceptance criteria.** Architecture diagram (component topology), flowchart (URL lifecycle), and two sequence diagrams (crawl→index; query→cited answer), authored in Mermaid or draw.io with **both source and PNG committed**. Diagrams must match the implemented system, not the original plan — update anything that drifted.
**Tests.** Visual review against `ARCHITECTURE.md` §4, §4.1, §4.2.
**Commit.** `docs: add architecture, flowchart and sequence diagrams`
**DoD.** No diagram shows a component that doesn't exist in the repo.

### Task 11.5 — Report assembly
**Goal.** Consolidate the incrementally written report.
**Files.** `docs/REPORT.md`
**Acceptance criteria.** Every section from Task 0.3 filled with real content, real numbers, and real screenshots. Technology justifications each include the rejected alternative. Chunking trade-offs discussed. Retrieval quality and scaling results included with actual figures. Compliance section cross-references `COMPLIANCE.md`. Risks and trade-offs stated honestly, including anything cut.
**Tests.** Cross-check against the §10 checklist.
**Commit.** `docs: assemble final project report with results and screenshots`
**DoD.** No placeholder text remains.

### Task 11.6 — Video recording
**Goal.** Required deliverable covering each phase with reasoning.
**Files.** `docs/media/*`
**Acceptance criteria.** Segments assembled from clips recorded throughout (§7): architecture walkthrough → live crawl with worker scaling → worker kill and recovery → DLQ inspect and requeue → version diff → RAG question with citations → eval and benchmark numbers. Narration explains *why*, not just *what*.
**Tests.** Playback review against the checklist.
**Commit.** `docs: add project walkthrough video`
**DoD.** Every phase is represented and every key decision is verbally justified.

### Task 11.7 — Final review and release
**Goal.** Ship it.
**Files.** repo-wide
**Acceptance criteria.** §10 checklist fully ticked; CI green; no `TODO`/`FIXME` in reachable code; no secrets in history; `.env.example` complete; fresh-clone demo verified once more; tag `v1.0.0`.
**Tests.** Full suite green; fresh-clone demo works.
**Commit.** `chore: final review and v1.0.0 release`
**DoD.** ⚠ A stranger can clone, run, and understand the project without asking a question.

---

# 6. Testing Strategy

## 6.1 Testing pyramid for this project

| Level | Count (approx.) | Runtime | Runs |
|---|---|---|---|
| Unit (no I/O) | ~120 | <10 s | Every save, every push |
| Integration (real PG + Redis) | ~40 | <90 s | Every push |
| E2E (fixture site, full stack) | ~5 | <3 min | Every PR |
| Chaos (fault injection) | ~5 | <3 min | Every PR |
| Performance / benchmark | 3 configs | ~10 min | Manual, Phase 10 |
| Evaluation (retrieval quality) | 30 queries × 3 configs | ~2 min | Manual, Phase 10 |

## 6.2 What gets tested in each phase

**Phase 0–1 (Infrastructure).** Config loading and override; logging trace propagation; DB session rollback; model round-trips and constraints; schema bootstrap idempotency; Celery ping round-trip; **`visibility_timeout > max task time_limit`**; health/readiness including the degraded case; Playwright container smoke; LLM provider smoke.

**Phase 2 (Crawling) — the heaviest unit-test phase.** Canonicalization (≥25 cases + idempotency property); robots allow/deny/`Crawl-delay`/fail-closed; **token bucket under 20-way concurrency**; dedupe exactly-one-winner under 50-way concurrency; breaker state machine including cooldown doubling; admission ordering (robots checked before tokens consumed); HTTP conditional GET, redirect-to-disallowed, size cap, timeout classes; error classification per status; **jitter variance**; DLQ capture and replay-from-payload-alone; **no-sleep assertion on rate-limit deferral**; render adapter resource blocking and memory bound; escalation heuristic; pagination strategies; **worker SIGKILL chaos test**.

**Phase 3 (Processing).** Boilerplate fallback tiers against 5 real-world HTML fixtures; table extraction across 7 shapes including 100-row split with repeated headers; PDF success/oversized/encrypted/corrupt; metadata sources; code-block byte fidelity; schema validators; link filtering by depth, pattern, nofollow.

**Phase 4 (Versioning).** Hash stability against rotating timestamps; each change-detection tier; **exactly-one-active-version under concurrency**; diff correctness and truncation; interval convergence; recrawl planner budget and priority.

**Phase 5 (Indexing).** Chunk token bounds; atomic units never split; overlap sentence alignment; orphan merging; **char offset round-trip**; embedder determinism across processes; **chunk diff produces 1 embed for a 1-paragraph edit**; vector store excludes inactive chunks on every path; index usage confirmed by `EXPLAIN`; transactional activation survives mid-pipeline failure.

**Phase 6 (RAG).** **Hybrid beats keyword-only and semantic-only on their respective blind-spot queries**; diversity cap enforcement; reranker ordering and graceful fallback; context token budget; provider fallback chain; prompt delimiting structure; citation mapping with out-of-range markers dropped and **no URL from model output**; multi-source synthesis cites ≥2 domains; refusal path; every degradation rung returns 200.

**Phase 7 (API).** Envelope and problem-details shape; trace id in every error; auth 401/429; **cursor pagination stability under concurrent inserts**; all three search modes; SSE token order and disconnect cancellation; stats field correctness; DLQ grouping and requeue; **domain PATCH cannot loosen `Crawl-delay`**.

**Phase 8 (Frontend).** Primitive rendering; streaming render with mocked SSE; citation chip expansion; mode toggle refetch; table rendering; diff highlighting; form validation; chart rendering from fixture data.

**Phase 9.** Full-pipeline E2E; incremental/versioning E2E with embedding-call assertion; all chaos scenarios; coverage gates.

**Phase 10.** Retrieval metrics on the golden set; three ablations; scaling benchmark at 2/4/8 workers × 3 runs.

## 6.3 Testing rules

- **Never mock Postgres.** Half the logic is SQL, pgvector, and `tsvector`; SQLite would test nothing. Use CI service containers.
- **Never hit third-party sites from tests.** `respx` for unit tests, the nginx fixture site for E2E. This is both a reliability and an ethics requirement.
- **Mock the LLM in all automated tests.** Real provider calls are non-deterministic, slow, and metered. Real calls happen only in Phase 10 evaluation and manual demos.
- **Every bug found manually gets a regression test in the same commit as the fix.**
- **Concurrency claims require concurrency tests.** Rate limiting, dedupe, and version activation are all correctness-under-concurrency features — a single-threaded test proves nothing about them.

---

# 7. Documentation Plan

**The report and video are built incrementally.** Every phase ends with a documentation task. This is not optional overhead — leaving it to the end is the most common way projects like this lose marks on deliverables that were actually completed.

| Phase | Report section to update | Screenshots | Benchmark to record | Diagram to update | Video clip (30–90 s) |
|---|---|---|---|---|---|
| **0** | Overview; report skeleton | — | — | — | — |
| **1** | Technology Justifications (infra); Environment Setup | `docker compose ps` all healthy; CI green run; Swagger UI at `/docs` | Image build time; container memory per role | Draft architecture diagram | *"Project structure and one-image-many-roles"* — walk the repo and `entrypoint.sh` |
| **2** | Distributed Design; Fault Tolerance; Ethics (robots enforcement) | Flower with 4 fetch workers; crawl progress; DLQ with entries; robots-skipped counter | **Benchmark run 1: 2 vs. 4 workers** | Flowchart (URL lifecycle) | ⚠ *"Distributed crawling"* — scale 2→4→8, watch throughput climb. ⚠ *"Worker crash recovery"* — SIGKILL a worker, crawl completes. **Record both immediately — these are the highest-value clips in the project.** |
| **3** | Processing Pipeline; Multi-content-type handling | Extracted table as Markdown; PDF text; validation error dead-lettered | Pages/sec processing throughput | — | *"Raw HTML to structured content"* — before/after side by side |
| **4** | Versioning; Incremental Crawling | Version timeline; unified diff; recrawl showing zero new versions | % of recrawls short-circuited at each tier | Sequence diagram: crawl → index | *"Change detection"* — recrawl unchanged (nothing), edit, recrawl (one version + diff) |
| **5** | RAG Design; Chunking Trade-offs | Chunk boundaries visualization; **embed-count log showing 1 instead of 40** | Embedding throughput; index build time | — | ⚠ *"Incremental re-embedding"* — edit one paragraph, show the log proving one embedding call. Strongest technical moment in the project. |
| **6** | RAG Design; Retrieval Quality | Streamed answer with citations; multi-source answer citing 2 domains; refusal response | Retrieval latency p50/p95 | Sequence diagram: query → cited answer | *"Grounded QA"* — ask a multi-source question, expand citations, then ask an out-of-corpus question to show refusal |
| **7** | API Design | Swagger UI full endpoint list; `curl -N` streaming SSE | Endpoint latencies | — | *"API tour"* — walk Swagger, curl `/ask` |
| **8** | UI | All five views; System view during a live scale-up | — | — | *"UI walkthrough"* — all five views, ending on System during a scale-up |
| **9** | Testing Strategy | Full test suite green; coverage report; chaos test passing | Suite runtime | — | *"Test suite"* — run `make test`, show chaos tests passing |
| **10** | Retrieval Quality Results; Scaling Results | Eval metrics table; ablation comparison; scaling chart in System view | **Final: eval metrics + ablations + 2/4/8 benchmark** | — | ⚠ *"Measured results"* — run `make eval`, narrate Recall@5 and the reranker delta; show the scaling curve **and explain the plateau** |
| **11** | All remaining sections | Fresh-clone `make demo` | — | Final versions of all four diagrams | *"Architecture rationale"* — record last, when you can explain every decision fluently. This becomes the video's opening. |

## 7.1 Documentation rules

1. **Record the clip in the phase that produces it.** Reproducing a worker-crash demo in Phase 11 costs 30 minutes; recording it in Phase 2 costs 3.
2. **Screenshot before moving on.** The state that made a good screenshot will not exist later.
3. **Every number in the report traces to a committed artifact** in `eval/results/` or `benchmarks/results/`.
4. **`DECISIONS.md` gets an entry whenever implementation reality diverges from the plan** — including why. This becomes the honest "Risks and Trade-offs" section, which is graded.
5. **Update a diagram the moment the system diverges from it.** A diagram that doesn't match the code is worse than no diagram.

---

# 8. Git Workflow

## 8.1 Branching

Trunk-based with short-lived feature branches. `main` is always green and always demo-able.

```
main                    ← protected, always deployable, CI must pass
└── feat/2.3-token-bucket        ← one task, hours not days
└── feat/5.1-chunker
└── fix/3.2-table-colspan
└── docs/phase-4-report
```

**Naming:** `<type>/<task-id>-<slug>` where type ∈ `feat | fix | test | docs | chore | ci | refactor | perf`. Including the task ID makes the branch traceable to this plan.

**Rule:** a branch lives for one task and is deleted after merge. If a branch survives longer than a session, the task was too big.

## 8.2 Commit messages

Conventional Commits, mandatory:

```
<type>(<scope>): <imperative summary under 72 chars>

<body: what and why, not how — wrap at 80>

Task: 5.3
Refs: ARCHITECTURE.md §12.4
```

**Scopes:** `core, frontier, fetcher, extract, versioning, indexing, rag, api, tasks, cli, ui, infra, eval, docs`.

**Rules:**
- One logical change per commit. Touching the chunker and the API is two commits.
- Never commit failing code; `make check` is the gate.
- Body explains **why**, since the diff already shows what.
- Reference the task ID and the architecture section — this makes the history self-documenting, and commit history is a graded deliverable.
- Aim for **60–90 commits** across the project. Three giant commits will cost marks that 80 small ones earn for free.

## 8.3 Pull requests

Because this is a solo project, PRs are for **self-review discipline and a paper trail**, not approval gating.

- One PR per task; squash-merge into `main`.
- PR title = the commit message summary.
- PR body template:
  ```
  ## Task
  <ID and goal from IMPLEMENTATION_PLAN.md>
  ## Changes
  <bullets>
  ## Acceptance criteria
  - [ ] <copied from the task>
  ## Tests
  <what was added and what it proves>
  ## Architecture compliance
  <confirmation that no frozen decision was altered>
  ```
- CI must be green before merge. No exceptions, including at hour 40.
- **Self-review the diff in the GitHub UI before merging.** Reading your own diff in a different context catches a surprising amount.

## 8.4 Milestones

One GitHub milestone per phase, with its tasks as issues. Milestone closes when the phase's Definition of Done is met.

Tags at phase boundaries — these are the "stoppable" checkpoints the objectives require:

| Tag | State | Demo-able as |
|---|---|---|
| `v0.1.0-infra` | Phase 1 | Containerized stack, health checks, CI |
| `v0.2.0-crawler` | Phase 2 | Distributed fault-tolerant crawler |
| `v0.3.0-processing` | Phase 3 | + structured multi-type extraction |
| `v0.4.0-versioning` | Phase 4 | + history and incremental crawling |
| `v0.5.0-indexing` | Phase 5 | + semantic search |
| `v0.6.0-rag` | Phase 6 | + grounded QA with citations |
| `v0.7.0-api` | Phase 7 | + complete REST API |
| `v0.8.0-ui` | Phase 8 | + full web application |
| `v0.9.0-tested` | Phases 9–10 | + measured quality and scaling |
| `v1.0.0` | Phase 11 | Final submission |

**Every tag is a working system.** If time runs out at `v0.6.0`, you submit a working distributed crawler with RAG and no UI — a defensible partial delivery. That property is the whole reason for this phase ordering.

---

# 9. Risks

## 9.1 Per-phase risk register

### Phase 0–1 — Infrastructure
- **Highest risk:** ⚠ **Playwright fails to containerize** (Architecture risk #1: High/High). Browser dependencies, memory, headless quirks in Docker.
- **Fallback:** Use the official Microsoft Playwright Python image verbatim; do not build browsers from a slim base. If it still fails, run the render worker outside Docker as a host process pointed at the same Redis/Postgres (the architecture permits this — workers are stateless and location-independent) and document it as a known deviation.
- **Scope reduction:** Reduce to one JS site instead of a JS strategy suite.
- **Secondary risk:** pgvector extension unavailable in the chosen image. **Fallback:** pin `pgvector/pgvector:pg16` explicitly — never `postgres:16`.
- **Mitigation timing:** ⚠ Both spikes (1.8, 1.9) run in Phase 1. Do not defer them.

### Phase 2 — Distributed crawling
- **Highest risk:** Rate limiting or dedupe races under real concurrency, producing either impolite behaviour or duplicate work. Symptoms appear only under load, which is the worst time to find them.
- **Fallback:** The Lua token bucket and `SETNX` dedupe are correct by construction; the mitigation is the **concurrency tests in Tasks 2.3 and 2.4**. If a race is found, reduce worker concurrency until fixed — never ship an impolite crawler.
- **Scope reduction:** Drop per-domain concurrency limiting (keep the rate limit); drop the pause/resume controls.
- **Secondary risk:** Fixture site doesn't exercise real-world messiness. **Fallback:** save real HTML into `tests/fixtures/html/` for extractor unit tests.

### Phase 3 — Processing
- **Highest risk:** Boilerplate extraction returns empty or garbage on a real site, silently poisoning the index.
- **Fallback:** The three-tier fallback chain exists for this. Log which tier fired; if tier 3 fires often on a site, add a site-specific content selector to `sites.yaml` (a config change, not a code change).
- **Scope reduction:** Drop PDF extraction (Architecture §20 cut order #4). Prose + tables still satisfies the multi-content-type requirement.

### Phase 4 — Versioning
- **Highest risk:** Version churn — every recrawl creates a version because of rotating tokens or timestamps, making the feature useless and the history noisy.
- **Fallback:** This is exactly what the tier-3 `clean_hash` filter and the hashing normalization patterns are for. If churn persists, add patterns to the normalization config and reindex.
- **Scope reduction:** Drop adaptive scheduling (fixed interval); drop SimHash entirely (already marked stretch).

### Phase 5 — Indexing
- **Highest risk:** Embedding throughput too slow on CPU, making full indexing take hours and blocking Phase 6.
- **Fallback:** Increase batch size; scale embed workers; reduce the corpus to a representative subset for the demo (crawl 1,000 pages, index 300 — and say so).
- **Scope reduction:** Reduce the corpus, never the chunking quality. The chunking strategy is explicitly graded; corpus size is not.
- **Secondary risk:** HNSW build slow on the full corpus. **Fallback:** build after bulk load (already the design); temporarily lower `ef_construction`.

### Phase 6 — RAG
- **Highest risk:** ⚠ LLM provider unavailable during the demo or evaluation (Architecture risk #4: Medium/High).
- **Fallback:** Provider fallback chain plus Ollama, all built in Task 6.5. **Test the fallback before recording, not during.** Pull the Ollama model to disk in advance.
- **Scope reduction:** Drop `/summarize` (cut order #2); use non-streaming responses if SSE misbehaves.
- **Secondary risk:** Retrieval quality poor on the real corpus. **Fallback:** Hybrid + reranker + heading-path prefix are all quality insurance; the golden set surfaces problems early, which is the point of building it before you need it.

### Phase 7 — API
- **Highest risk:** SSE streaming behaves inconsistently through proxies or the dev server.
- **Fallback:** Non-streaming mode is built into Task 7.5 from the start. Demo non-streaming if needed — a correct answer beats a pretty one.
- **Scope reduction:** Drop bulk DLQ requeue; drop job pause/resume.

### Phase 8 — Frontend
- **Highest risk:** Time overrun — UI work expands to fill available time, and it's the last major phase before delivery.
- **Fallback:** Build views in strict priority order: **Ask → System → Search → Pages → Crawls**. Ask and System carry the demo; the rest are supporting.
- **Scope reduction:** Drop the diff viewer (show version list only); drop the throughput chart (show numbers in a table); accept unpolished styling. **Function over beauty** (Architecture cut order #6).

### Phase 9 — Testing
- **Highest risk:** Flaky E2E tests consuming debugging time near the deadline.
- **Fallback:** Fixture site + mocked LLM removes almost all nondeterminism. Quarantine a persistently flaky test with a marker and document it rather than losing an hour.
- **Scope reduction:** Lower coverage gates; keep the chaos tests (they're graded evidence) and drop lower-value unit tests.

### Phase 10 — Evaluation
- **Highest risk:** Golden set construction takes longer than budgeted, or metrics come out poor.
- **Fallback:** Reduce to 20 questions but **keep all four categories** — category coverage matters more than count. Poor metrics are still a result: report them honestly with an analysis of why, which reads as engineering maturity rather than failure.
- **Scope reduction:** Run one ablation (reranker on/off) instead of three. It's the most compelling one.

### Phase 11 — Delivery
- **Highest risk:** ⚠ Documentation and video compressed into the final hours, producing weak deliverables for strong work.
- **Fallback:** The §7 incremental documentation plan is the mitigation. **If you have followed it, Phase 11 is assembly, not creation.** If you have not, stop coding immediately and document — the report and video are explicitly graded deliverables.
- **Scope reduction:** Shorter video with tighter narration; screenshots instead of clips for lower-value phases.

## 9.2 Global scope-cut ladder

Decided **now**, executed without renegotiation. Cut strictly top-down:

1. SimHash near-duplicate detection (Task 4.7)
2. `/summarize` endpoint (Task 7.5, partial)
3. Prometheus/Grafana (never started — Flower covers it)
4. PDF/linked-document extraction (Task 3.3)
5. Adaptive recrawl scheduling (Task 4.5)
6. Frontend polish; then Crawls view, then Pages view
7. Ablation studies beyond the reranker (Task 10.3)

**Never cut:** distributed workers, DLQ, versioning, hybrid retrieval, citations, CI, containerization, the chaos test, the compliance document, the video. Those are the assignment.

## 9.3 Time checkpoints

| Elapsed | Must be complete | If behind |
|---|---|---|
| 4 h | Phase 1 (both spikes green) | ⚠ Stop and fix infrastructure. Nothing else matters yet. |
| 12 h | Phase 2 | Cut render recipes to one strategy; cut pagination to URL-pattern only |
| 18 h | Phases 3–4 | Cut PDF extraction and adaptive scheduling |
| 24 h | Phase 5 | Reduce corpus size; do not touch chunking quality |
| 30 h | Phase 6 | Non-streaming only; drop `/summarize` |
| 36 h | Phases 7–8 | Ask + System views only |
| 42 h | Phases 9–10 | 20-question golden set; one ablation |
| 48 h | Phase 11 | Submit — a working partial system with excellent documentation beats a complete system with none |

---

# 10. Final Checklist

Each item maps to assignment requirements (F/N identifiers from `ARCHITECTURE.md` §1 and Appendix A).

## Environment & Infrastructure
- [ ] Language choice (Python 3.12) justified in the report with a rejected alternative — *N5*
- [ ] Git repository with 60+ meaningful, conventionally formatted commits — *N4*
- [ ] CI pipeline runs lint, type-check, and tests automatically on every push; badge green — *N3*
- [ ] Every component containerized as an independently replicable unit — *N2*
- [ ] `docker compose up --scale fetch-worker=N` runs N independent worker containers — *N1*
- [ ] Fresh clone reaches a working system via `make demo` — *N10*

## Web Scraping Module
- [ ] Static HTML crawling works — *F1*
- [ ] JavaScript-rendered pages crawled via Playwright — *F2*
- [ ] Pagination and infinite scroll handled; 500+ pages crawled from one site — *F3*
- [ ] HTML parsed with selectolax + BeautifulSoup + trafilatura, each justified — *F4*
- [ ] robots.txt honoured; per-domain rate limiting; exponential backoff with jitter — *F5*
- [ ] Content deduplicated by URL canonicalization and content hashing — *F6*
- [ ] Incremental re-crawl: 304 / raw-hash / clean-hash tiers all demonstrated — *F7*
- [ ] Scraping distributed across multiple independent workers via Celery/Redis — *F8*
- [ ] Horizontal scaling demonstrated: benchmark at 2/4/8 workers, chart committed, plateau explained — *F9*
- [ ] Raw extracted data stored in PostgreSQL — *F10*
- [ ] Worker crash, network timeout, and IP block all handled; retries, backoff, DLQ all demonstrated — *F11*

## Data Processing Module
- [ ] Markup, scripts, and boilerplate stripped with a three-tier fallback — *F12*
- [ ] Data normalized and validated against a Pydantic schema — *F13*
- [ ] More than one content type handled: prose, tables, linked documents, lists, code — *F14*
- [ ] Cleaned data versioned append-only with diffs; recrawls never overwrite silently — *F15*

## RAG Module
- [ ] Deliberate structure-aware chunking implemented; trade-offs discussed in the report — *F16*
- [ ] Vectors stored in pgvector with an HNSW index — *F17*
- [ ] LLM connected via a provider abstraction with a working fallback — *F18*
- [ ] Retrieval function returns most-relevant content (hybrid + RRF + rerank) — *F19*
- [ ] A single answer synthesizes information from more than one scraped source — *F20*
- [ ] Retrieval quality measured: Recall@5, MRR, hit-rate on a 30-question golden set — *F23*
- [ ] At least one ablation study recorded with a measured delta — *F23*

## API
- [ ] Endpoint for fetching raw scraped data — *F21*
- [ ] Endpoint for querying processed/enhanced content — *F21*
- [ ] Keyword search endpoint — *F21*
- [ ] Semantic search endpoint — *F21*
- [ ] RAG QA endpoint returning a generated answer with citations to specific source URLs — *F21*
- [ ] Every citation URL originates from the database, never from model output — *F21*

## Web UI
- [ ] Built with React; connected to the backend API — *F22*
- [ ] Real-time data access (live crawl progress, streaming answers) — *F22*
- [ ] Search functionality against indexed data — *F22*

## Fault Tolerance
- [ ] Worker killed mid-task; crawl completes with zero pages lost — *F24*
- [ ] Dead-letter queue inspectable, groupable, and replayable via API — *F11*
- [ ] Circuit breaker trips on simulated IP block and recovers — *F11*
- [ ] Graceful degradation verified for LLM, embedder, reranker, and render outages — *F24*

## Testing
- [ ] Unit, integration, E2E, and chaos suites all present and green
- [ ] Full suite runs offline with no third-party network access
- [ ] Coverage gates enforced in CI

## Documentation & Delivery
- [ ] All technology choices justified with at least one rejected alternative each — *N5*
- [ ] Architecture diagram committed (source + image) — *N6*
- [ ] Flowchart of the workflow committed — *N6*
- [ ] Sequence diagrams for crawl→index and query→answer committed — *N6*
- [ ] Ethics/compliance note: robots.txt and ToS reviewed per domain, with real skip counts — *N7*
- [ ] Video recording covering every phase with reasoning narrated — *N8*
- [ ] Tested on ≥3 sites: static, JavaScript-rendered, and 500+ pages — *N9*
- [ ] All source code, configs, and sample data delivered — *N10*
- [ ] Written report complete with real numbers and screenshots, no placeholders
- [ ] `v1.0.0` tagged; no secrets in history; no reachable TODOs

---

# Appendix A — Task Index

| Phase | Tasks | Budget |
|---|---|---|
| 0 — Bootstrap | 0.1 – 0.3 | 1.0 h |
| 1 — Infrastructure & Risk Retirement | 1.1 – 1.13 | 3.5 h |
| 2 — Distributed Crawling | 2.1 – 2.18 | 8.0 h |
| 3 — Processing | 3.1 – 3.7 | 4.0 h |
| 4 — Versioning | 4.1 – 4.7 | 3.5 h |
| 5 — Indexing | 5.1 – 5.7 | 4.5 h |
| 6 — RAG | 6.1 – 6.8 | 4.5 h |
| 7 — API | 7.1 – 7.8 | 3.0 h |
| 8 — Frontend | 8.1 – 8.8 | 4.0 h |
| 9 — Testing | 9.1 – 9.5 | 2.5 h |
| 10 — Evaluation | 10.1 – 10.4 | 2.0 h |
| 11 — Delivery | 11.1 – 11.7 | 3.0 h |
| **Total** | **90 tasks** | **43.5 h** |

---

# Appendix B — Critical Path

Tasks that block the most downstream work. Protect these; if one slips, the schedule slips.

```
1.8  Playwright spike        → blocks all rendering (2.11, 2.12, 2.13, F2)
1.10 Celery app              → blocks every task (2.10 onward)
1.4  Models                  → blocks every persistence operation
2.6  Admission               → blocks all fetching
2.10 fetch_page              → blocks the entire pipeline
3.5  ExtractedPage schema    → blocks versioning and indexing
4.3  Version writer          → blocks indexing (chunks attach to versions)
5.4  VectorStore             → blocks all retrieval
6.1  Hybrid retrieval        → blocks the RAG engine and the API
7.8  Type generation         → blocks the frontend
```

**Reading:** Tasks 1.8 and 1.10 are the two most dangerous items in the entire plan. Both are in Phase 1 by design.

---

# Appendix C — Potential Improvements

Recorded as required. **None of these are reflected in the plan above and none should be implemented during this build.** They are noted so that future work is informed rather than rediscovered.

1. **Alembic from day one.** The architecture defers migrations because there is no production data. Correct for this build; the moment this repo is reused as the reference implementation (a stated goal), the first task should be introducing Alembic before any schema drift accumulates.

2. **Raw HTML in object storage from the start.** Storing raw HTML in Postgres is right at 1,000 pages. The `PageVersion.raw_html` field could be an indirection (`raw_ref`) from day one, making the S3/MinIO migration a storage-backend swap rather than a schema change. Cheap to do early, expensive to retrofit.

3. **Contract tests for the `VectorStore` Protocol.** The abstraction exists to enable a Qdrant migration. A shared contract test suite that any implementation must pass would make that migration genuinely mechanical. Roughly 1 hour, deferred because there's only one implementation today.

4. **Per-domain worker affinity as an optional routing mode.** Stateless workers are correct and non-negotiable. But an *optional* routing hint that sends same-domain tasks to the same worker would improve HTTP connection reuse. Would need care not to violate the statelessness invariant.

5. **A structured "crawl plan" entity.** `sites.yaml` and `crawl_jobs` overlap somewhat — the former is static config, the latter dynamic state. A first-class `CrawlPlan` entity would unify them and make plans versionable and API-manageable.

6. **Embedding-model version tracking on chunks.** If the embedding model is ever changed, every vector becomes stale and incomparable, but nothing in the current schema records which model produced a vector. A `model_version` column on `chunks` would make that migration detectable and incremental. **This is the one I'd most likely add if there were spare time** — it's a single column with disproportionate future value.

7. **Retrieval quality regression gate in CI.** Once the golden set exists, CI could fail a PR that drops Recall@5 below a threshold. Deferred because eval requires an LLM/model load that would slow CI, but this is the natural end state.

8. **Structured logging of admission decisions as events.** Currently admission outcomes increment counters. Emitting them as structured events into a table would enable much richer compliance reporting ("show me every URL we declined and why"), which strengthens the ethics story.

---

**End of implementation plan.** Execute tasks in order. Do not skip the Phase 1 spikes. Record clips as you go.
