# Distributed RAG-Based Web Scraper Framework
## System Architecture Document

**Role:** Principal Architect
**Status:** Design approved for a 2-day implementation window
**Guiding principle:** *Maximize architectural quality per unit of complexity.*

---

# 1. Assignment Requirements Summary

## 1.1 Functional requirements (extracted from the PDF)

| # | Requirement | Source section |
|---|---|---|
| F1 | Crawl **static HTML** pages | Task 2 |
| F2 | Crawl **JavaScript-rendered** pages | Task 2 |
| F3 | Handle **pagination / infinite scroll / 500+ pages** | Project Requirements |
| F4 | Parse HTML with a real parsing library | Task 2 |
| F5 | Honor **robots.txt**, per-domain rate limiting, **exponential backoff** | Task 2 + Ethics note |
| F6 | **Deduplicate** content (e.g. content hashing) | Task 2 |
| F7 | **Incremental re-crawl** — only re-fetch pages that changed | Task 2 |
| F8 | Distribute tasks over **multiple independent worker instances** via a job queue | Task 2 + Objectives |
| F9 | Demonstrate **horizontal scaling** (more workers ⇒ measurably faster crawl) | Task 2 |
| F10 | Store **raw** extracted data in a database | Task 2 |
| F11 | Handle worker crash / network timeout / IP block with **retries, backoff, DLQ** | Task 2 |
| F12 | Strip markup/scripts/boilerplate | Task 3 |
| F13 | Normalize to a structured format with **schema validation** | Task 3 |
| F14 | Handle **more than one content type** (body text, tables, linked documents) | Task 3 |
| F15 | Store cleaned data with **versioning** (history, not silent overwrite) | Task 3 |
| F16 | **Deliberate chunking strategy** (not naive fixed-length) + trade-off discussion | Task 4 |
| F17 | Store embeddings in a **vector database** | Task 4 |
| F18 | Connect an **LLM** for summaries and answers | Task 4 |
| F19 | **Retrieval function** returning most relevant content for a query | Task 4 |
| F20 | Answers that **synthesize multiple sources** in one response | Task 4 |
| F21 | REST API: raw data, processed content, **keyword search**, **semantic search**, **RAG QA with citations to source URLs** | Task 5 |
| F22 | Web UI connected to the API with search | Task 6 |
| F23 | **Measurable retrieval quality** | Objectives |
| F24 | **Graceful recovery** from worker/node failure | Objectives |

## 1.2 Non-functional / delivery requirements

| # | Requirement |
|---|---|
| N1 | Genuinely distributed — *multiple independent worker instances, not just multiple processes on one machine* |
| N2 | Each component **containerized** as an independently replicable unit |
| N3 | **CI pipeline** running lint + tests on every push |
| N4 | Git repo with **clear commit history** |
| N5 | Every technology choice justified **against a realistic alternative** |
| N6 | Architecture diagram + **flowchart** + **sequence diagram(s)** |
| N7 | Ethics/compliance note on robots.txt and ToS |
| N8 | Video walkthrough of each phase |
| N9 | Tested on **≥3 sites** meeting the static / JS / scale profiles |
| N10 | Deliver all source, configs, and sample data |

## 1.3 Ambiguous requirements and my interpretation

The PDF leaves five things genuinely open. I state my reading and my reason, as instructed.

**(a) "Multiple independent worker instances, not just multiple processes on one machine."**
*Interpretation:* the unit of scaling must be a **container that owns no local state** and can be started on any host, discovering work purely through the queue and the database. I satisfy this with `docker compose up --scale fetch-worker=N`, where each replica is a separate container with its own network identity, and I document that the identical image runs unchanged on a second physical host by pointing `REDIS_URL`/`DATABASE_URL` at the shared services.
*Why this reading:* the assignment's own example ("separate containers, processes, or machines") explicitly admits containers. The intent of the clause is *no shared local state, no coordinator process on the box* — not "you must rent three VMs." I will still record a two-host run in the video if time permits, because it costs 10 minutes and removes all doubt.

**(b) "500+ pages of content, or the practical equivalent."**
*Interpretation:* ≥500 **distinct fetched URLs that produce indexed content**, not 500 requests. I target ~1,000 pages on the static site so the horizontal-scaling benchmark (F9) has enough work to show a clean speedup curve.

**(c) "Measurable retrieval quality."**
*Interpretation:* a small **hand-built golden set** (30 question→expected-source-URL pairs) plus an offline script reporting **Recall@5, MRR, and hit-rate**, checked into the repo and runnable as `make eval`. This is the cheapest thing that turns "measurable" from a claim into an artifact. I explicitly reject LLM-as-judge scoring for a 2-day build: it is non-deterministic, costs money per run, and cannot be defended in a viva as easily as a fixed golden set.

**(d) "Basic versioning."**
*Interpretation:* **append-only immutable versions** of cleaned content per URL, keyed by content hash, with `first_seen`/`last_seen` timestamps and a monotonic `version_no`. Not a full temporal database, not CRDTs, not a diff-storage engine. I *do* store a unified text diff per version because it is ~15 lines of code and makes the UI's "what changed" view compelling in the video.

**(e) "Handle more than one content type."**
*Interpretation:* three extractors in one pipeline — **prose blocks**, **HTML tables** (serialized to Markdown so they survive embedding), and **linked documents** (PDF text extraction for same-domain PDF links, depth-1 only). I reject images/OCR: high effort, no assignment credit.

---

# 2. Executive Summary

**The architecture is a modular monolith deployed as a fleet of role-specialized, stateless workers.**

One Python package. One Docker image. The image's entrypoint decides what the container *is*: an API server, a scheduler, a fetch worker, a render worker, a process worker, or an embed worker. State lives entirely in **PostgreSQL** (relational + vector, via pgvector) and **Redis** (broker + politeness + cache). Nothing is stored on a worker's disk.

This gives the assignment everything it asks for and gives you the thing a company actually builds:

- **Genuinely distributed** — N replicas of each worker role, coordinated only through the queue and DB. Kill any container mid-task; the job is redelivered and completes. (N1, F8, F24)
- **One database, two jobs** — PostgreSQL stores raw pages, versions, chunks, *and* the vectors (pgvector) *and* powers keyword search (`tsvector`). This single decision removes an entire service, an entire consistency problem, and an entire class of bugs, while making hybrid search a **single SQL query**. (F10, F17, F21)
- **Four queues, not one** — fetch / render / process / embed are separated because their resource profiles are wildly different (a Playwright container needs ~700 MB; an HTTP fetcher needs ~40 MB). Separate queues means you scale the actual bottleneck instead of over-provisioning everything. This is the single most defensible design decision in the system.
- **Failure is a first-class path** — bounded retries with exponential backoff + jitter, a real DLQ table with a requeue endpoint, `acks_late` so crashes redeliver, and per-domain circuit breakers for IP-block scenarios. (F11, F24)
- **Change-aware indexing** — conditional GET (ETag/Last-Modified) → content hash → chunk-level hash. A page that changed one paragraph re-embeds one chunk, not the whole document. This is the part that makes the system look expensive to build and is actually ~60 lines. (F6, F7, F15)

**Explicitly rejected as complexity without value at this scale:** Kubernetes, Kafka, Elasticsearch, a separate vector database, microservice repos, a service mesh, gRPC between services, Grafana/Prometheus as a hard requirement, LangChain/LlamaIndex, and a Next.js frontend. Each rejection is justified in §7 and §22.

**Complexity budget:** 6 container roles, 3 infrastructure services (Postgres, Redis, plus optional Ollama), 1 codebase, 1 image, ~2,500 lines of Python, ~600 lines of TypeScript.

---

# 3. Overall Architecture

## 3.1 The core shape: modular monolith, distributed execution

There are two axes people confuse.

| Axis | Choice | Reason |
|---|---|---|
| **Code organization** | Monorepo, one Python package, strict module boundaries | One dependency set, one test suite, one CI job, atomic refactors. A 2-day project split into 5 repos is a 2-day project that ships nothing. |
| **Runtime topology** | 6 independently scalable container roles | This is where "distributed" is earned. Roles scale independently and fail independently. |

You get microservice *operational* properties without microservice *development* tax. This is exactly what mature teams do before they have the headcount to justify service boundaries — and it is the honest answer for a system this size.

**Module boundaries inside the package** (enforced by import rules in the linter, so they don't rot):

```
ragcrawl/
├── core/          # config, logging, db session, redis client, models  ← imported by all
├── frontier/      # URL canonicalization, robots.txt, politeness, scheduling
├── fetcher/       # HTTP client, render adapter, retry policy
├── extract/       # boilerplate removal, tables, PDF, schema validation
├── versioning/    # hashing, version diffing, change detection
├── indexing/      # chunking, embedding, vector upsert/retire
├── rag/           # retrieval, reranking, prompt assembly, LLM adapter
├── api/           # FastAPI routers, DTOs, dependencies
├── tasks/         # Celery task definitions (thin — orchestration only)
└── cli/           # seed, benchmark, eval, admin commands
```

**Rule:** `tasks/` contains no business logic. A Celery task is ≤15 lines: load input, call a domain function, persist result, decide next task. This is why the whole system is testable without a broker running, and why swapping Celery for anything else later is a one-file change.

## 3.2 Deployment topology

```
                 ┌──────────────────────────────────────────┐
                 │   ONE IMAGE: ragcrawl:latest             │
                 │   entrypoint chooses the role            │
                 └──────────────────────────────────────────┘
                        │        │        │        │
        ┌───────────────┼────────┼────────┼────────┼───────────────┐
        ▼               ▼        ▼        ▼        ▼               ▼
      api          scheduler  fetch-w   render-w  process-w     embed-w
    (×1..N)          (×1)      (×N)      (×N)      (×N)          (×N)
        │               │        │        │        │               │
        └───────────────┴────────┴────┬───┴────────┴───────────────┘
                                      │
                      ┌───────────────┴────────────────┐
                      ▼                                ▼
              ┌───────────────┐              ┌──────────────────┐
              │     Redis     │              │   PostgreSQL 16  │
              │ broker+result │              │  + pgvector      │
              │ politeness    │              │  + tsvector FTS  │
              │ cache, locks  │              │  (all state)     │
              └───────────────┘              └──────────────────┘
```

Only the scheduler is a singleton, and even that is a soft constraint — it holds a Redis lock, so running two is safe (one idles as hot standby).

---

# 4. High-Level Component Diagram (ASCII)

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│                                   CLIENTS                                        │
│   ┌────────────────────────────────┐        ┌──────────────────────────────┐     │
│   │  React + Vite SPA              │        │  curl / Postman / Swagger UI │     │
│   │  Search · Ask · Pages · Jobs   │        │  (OpenAPI auto-generated)    │     │
│   └───────────────┬────────────────┘        └──────────────┬───────────────┘     │
└───────────────────┼──────────────────────────────────────  ┼─────────────────────┘
                    │            HTTP / JSON  +  SSE stream   │
                    └────────────────────┬────────────────────┘
                                         ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                            API SERVICE  (FastAPI, ×1..N)                         │
│  /crawl  /pages  /pages/{id}/versions  /search  /ask(SSE)  /jobs  /stats  /dlq   │
│  ── validates (Pydantic) ── authorizes (API key) ── rate-limits (Redis) ──       │
│  ── reads Postgres directly ── enqueues jobs ── NEVER scrapes inline ──          │
└───────┬─────────────────────────────────────────────────────────────┬────────────┘
        │ enqueue                                                     │ read/write
        ▼                                                             ▼
┌───────────────────────────────────────────┐        ┌────────────────────────────────┐
│              REDIS 7                      │        │        POSTGRESQL 16           │
│                                           │        │                                │
│  Broker queues (Celery):                  │        │  domains       crawl_jobs      │
│   ▸ q.fetch      ▸ q.render               │        │  pages         page_versions   │
│   ▸ q.process    ▸ q.embed                │        │  documents     chunks(vector)  │
│   ▸ q.dlq                                 │        │  dead_letters  qa_traces       │
│                                           │        │  eval_runs                     │
│  Coordination:                            │        │                                │
│   ▸ token bucket  ratelimit:{domain}      │        │  Extensions:                   │
│   ▸ circuit brkr  breaker:{domain}        │        │   ▸ pgvector  (HNSW index)     │
│   ▸ dedupe seen   seen:{crawl}:{urlhash}  │        │   ▸ pg_trgm   (fuzzy)          │
│   ▸ scheduler lock, embed cache           │        │   ▸ tsvector  (BM25-ish FTS)   │
└──────────┬────────────────────────────────┘        └───────▲────────────────────────┘
           │ consume                                         │
           │                                                 │ all workers read/write
   ┌───────┴──────────┬──────────────┬───────────────┬───────┴────────┐
   ▼                  ▼              ▼               ▼                ▼
┌────────────┐ ┌─────────────┐ ┌────────────┐ ┌──────────────┐ ┌─────────────┐
│ SCHEDULER  │ │ FETCH       │ │ RENDER     │ │ PROCESS      │ │ EMBED       │
│ (beat, ×1) │ │ WORKER ×N   │ │ WORKER ×N  │ │ WORKER ×N    │ │ WORKER ×N   │
│            │ │             │ │            │ │              │ │             │
│ seed URLs  │ │ httpx GET   │ │ Playwright │ │ trafilatura  │ │ chunk       │
│ recrawl    │ │ conditional │ │ Chromium   │ │ tables→MD    │ │ hash-diff   │
│  due pages │ │ robots gate │ │ scroll/    │ │ PDF extract  │ │ embed(batch)│
│ DLQ sweep  │ │ token bucket│ │ paginate   │ │ validate     │ │ upsert vec  │
│ metrics    │ │ backoff     │ │ net-idle   │ │ version+diff │ │ retire old  │
│ roll-up    │ │ ~40MB RAM   │ │ ~700MB RAM │ │ CPU-bound    │ │ CPU/GPU     │
│            │ │ conc=16     │ │ conc=2     │ │ conc=4       │ │ conc=2      │
└────────────┘ └──────┬──────┘ └─────┬──────┘ └──────┬───────┘ └──────┬──────┘
                      │ needs JS?    │               │                │
                      └──────────────┘               │                │
                             │                       │                │
                             └───────────────────────┴────────────────┘
                                    task chaining via queues
                                             │
                                             ▼
                              ┌──────────────────────────────┐
                              │   RAG ENGINE (in API proc)   │
                              │  hybrid retrieve → RRF fuse  │
                              │  → rerank → prompt → LLM     │
                              │  → cite → stream → trace     │
                              └───────────────┬──────────────┘
                                              ▼
                              ┌──────────────────────────────┐
                              │  LLM PROVIDER (adapter)      │
                              │  Claude Haiku / GPT-4o-mini  │
                              │  ── or ── Ollama (local)     │
                              └──────────────────────────────┘
```

## 4.1 Flowchart: a URL's complete lifecycle (required deliverable N6)

```
        ┌──────────────┐
        │ seed / link  │
        │ / recrawl due│
        └──────┬───────┘
               ▼
    ┌──────────────────────┐   dup   ┌──────────────┐
    │ canonicalize URL     ├────────►│  DROP        │
    │ + dedupe set check   │         └──────────────┘
    └──────────┬───────────┘
               ▼
    ┌──────────────────────┐  disallow ┌────────────────────────┐
    │ robots.txt allowed?  ├──────────►│ record skipped_robots  │
    └──────────┬───────────┘           └────────────────────────┘
               │ allowed
               ▼
    ┌──────────────────────┐   open    ┌────────────────────────┐
    │ circuit breaker open?├──────────►│ requeue + countdown 60s │
    └──────────┬───────────┘           └────────────────────────┘
               │ closed
               ▼
    ┌──────────────────────┐   empty   ┌────────────────────────┐
    │ per-domain token?    ├──────────►│ requeue + countdown    │
    └──────────┬───────────┘           │ (worker never sleeps)  │
               │ granted               └────────────────────────┘
               ▼
    ┌────────────────────────────────┐
    │ FETCH  httpx GET               │
    │ If-None-Match / If-Modified-*  │
    └───┬──────────┬──────────┬──────┘
        │304       │2xx       │ 429/5xx/timeout
        ▼          │          ▼
  ┌──────────┐     │   ┌──────────────────────┐  retries left  ┌─────────────┐
  │ touch    │     │   │ classify error       ├───────────────►│ retry w/    │
  │ last_seen│     │   │ trip breaker on 403/ │                │ backoff+    │
  │  STOP    │     │   │ 429 streak           │                │ jitter      │
  └──────────┘     │   └──────────┬───────────┘                └─────────────┘
                   │              │ exhausted
                   │              ▼
                   │      ┌───────────────┐
                   │      │ DEAD LETTER   │
                   │      │ (inspect/     │
                   │      │  requeue via  │
                   │      │  API)         │
                   │      └───────────────┘
                   ▼
        ┌────────────────────────┐  yes  ┌──────────────────────────┐
        │ needs JS rendering?    ├──────►│ q.render → Playwright    │
        │ (heuristic or config)  │       │ scroll / paginate / wait │
        └──────────┬─────────────┘       └────────────┬─────────────┘
                   │ no                               │
                   └──────────────┬───────────────────┘
                                  ▼
                    ┌─────────────────────────────┐
                    │ store raw HTML + headers    │
                    │ raw_hash = sha256(body)     │
                    └──────────────┬──────────────┘
                                   ▼
                    ┌─────────────────────────────┐  same  ┌──────────────┐
                    │ raw_hash == last version?   ├───────►│ touch, STOP  │
                    └──────────────┬──────────────┘        └──────────────┘
                                   │ changed
                                   ▼
                    ┌─────────────────────────────┐
                    │ PROCESS: strip boilerplate  │
                    │ extract prose|tables|PDFs   │
                    │ normalize + Pydantic valid. │
                    │ clean_hash                  │
                    └──────────────┬──────────────┘
                                   ▼
                    ┌─────────────────────────────┐  same  ┌──────────────┐
                    │ clean_hash == last version? ├───────►│ touch, STOP  │
                    │ (cosmetic-change filter)    │        └──────────────┘
                    └──────────────┬──────────────┘
                                   │ real change
                                   ▼
                    ┌─────────────────────────────┐
                    │ INSERT page_version (n+1)   │
                    │ + unified diff vs n         │
                    │ + enqueue discovered links  │
                    └──────────────┬──────────────┘
                                   ▼
                    ┌─────────────────────────────┐
                    │ CHUNK (structure-aware,     │
                    │ token-bounded, overlapped)  │
                    │ chunk_hash each             │
                    └──────────────┬──────────────┘
                                   ▼
                    ┌─────────────────────────────┐
                    │ diff vs previous version's  │
                    │ chunk hashes                │
                    │  unchanged → REUSE vector   │
                    │  new/edited → EMBED         │
                    │  removed    → RETIRE        │
                    └──────────────┬──────────────┘
                                   ▼
                    ┌─────────────────────────────┐
                    │ upsert vectors + tsvector   │
                    │ mark version ACTIVE         │
                    │ (atomic swap in one txn)    │
                    └──────────────┬──────────────┘
                                   ▼
                              ┌──────────┐
                              │ QUERYABLE│
                              └──────────┘
```

## 4.2 Sequence diagram: `/ask` (required deliverable N6)

```
User    UI        API        Postgres      Reranker     LLM
 │       │         │            │             │          │
 │ ask   │         │            │             │          │
 ├──────►│ POST /ask (SSE)      │             │          │
 │       ├────────►│            │             │          │
 │       │         │ embed(query) [local model, ~8ms]    │
 │       │         │            │             │          │
 │       │         │ ①vector KNN (HNSW, k=30) │          │
 │       │         ├───────────►│             │          │
 │       │         │◄───────────┤             │          │
 │       │         │ ②keyword FTS (ts_rank, k=30)        │
 │       │         ├───────────►│             │          │
 │       │         │◄───────────┤             │          │
 │       │         │ ③Reciprocal Rank Fusion → top 12    │
 │       │         │ ④diversity cap: ≤3 chunks/domain    │
 │       │         │   (forces multi-source synthesis)   │
 │       │         │            │             │          │
 │       │         │ ⑤cross-encoder rerank → top 6       │
 │       │         ├────────────────────────► │          │
 │       │         │◄──────────────────────── │          │
 │       │         │ ⑥build prompt: numbered [1..6]      │
 │       │         │   contexts w/ URL + title           │
 │       │         ├───────────────────────────────────► │
 │       │◄ token ─┤◄────────── stream ────────────────  │
 │◄ tok ─┤         │            │             │          │
 │       │         │ ⑦parse [n] markers → citation objs  │
 │       │◄ final ─┤   {url,title,snippet,score,version} │
 │◄──────┤         │            │             │          │
 │       │         │ ⑧persist qa_trace (query, ids,      │
 │       │         │   latency, model, answer)  ────────►│
```

---

# 5. Service Responsibilities

Each role is a container. Each has one job and one reason to scale.

### 5.1 `api` — FastAPI (stateless, ×1..N behind any LB)
- Serves REST + OpenAPI + SSE streaming for `/ask`.
- Validates every request/response with Pydantic v2.
- Reads Postgres directly for queries; **never performs I/O against target sites**.
- Enqueues crawl jobs; returns `202 Accepted` + `job_id` immediately.
- Hosts the RAG engine in-process (retrieval is a DB query; the only slow part is the LLM call, which is `await`ed — FastAPI's async model handles this at zero cost).
- **Scale when:** UI concurrency or QA request rate grows.

### 5.2 `scheduler` — Celery Beat + custom periodic tasks (×1, lock-guarded)
- Emits seed jobs for configured sites.
- **Recrawl planner:** every minute, selects pages whose `next_crawl_at <= now()` and enqueues them, respecting a global budget so a recrawl storm can't starve a fresh crawl.
- **Adaptive scheduling:** pages that changed last time get `interval × 0.5`; unchanged get `interval × 1.5`, clamped to `[1h, 30d]`. Cheap, and it's real crawler behavior.
- **DLQ sweeper:** ages out entries, emits alerts on threshold breach.
- **Stats roll-up:** materializes crawl throughput per minute so the UI dashboard and the scaling benchmark read one small table instead of aggregating millions of rows.
- **Never scales.** Holds `scheduler:leader` Redis lock with TTL; a second replica idles as standby.

### 5.3 `fetch-worker` — the workhorse (×N, high concurrency)
- Consumes `q.fetch`. Pool: **gevent/threads, concurrency 16–32** (pure network wait).
- Enforces robots.txt (cached), token bucket, circuit breaker — **in that order**, before any socket opens.
- Conditional GET with stored `ETag`/`Last-Modified`.
- Classifies outcomes; retries or dead-letters.
- Decides render-vs-not; forwards to `q.render` when needed.
- **Memory:** ~40 MB. **Scale when:** the fetch queue backlog grows — this is your primary scaling knob and the one you demo for F9.

### 5.4 `render-worker` — Playwright + Chromium (×N, low concurrency)
- Consumes `q.render`. Pool: **prefork, concurrency 2**, one persistent browser per process, fresh **context** per page (isolation without relaunch cost).
- Executes site-specific *render recipes*: `wait_for_selector`, infinite-scroll loop with stability detection, "load more" clicking, network-idle waiting.
- Returns post-JS DOM to the same storage path as fetch.
- Hard timeout (30 s) + `--max-tasks-per-child=50` to bound Chromium memory leaks.
- **Memory:** ~700 MB/replica. **Scale when:** render queue backs up — separately, because this is the expensive role.

### 5.5 `process-worker` — extraction & versioning (×N, CPU-bound)
- Boilerplate removal, multi-content-type extraction, normalization, schema validation.
- Computes `clean_hash`, decides whether a new version is warranted, writes `page_versions` + diff.
- Extracts and normalizes discovered links; enqueues them subject to depth/domain/dedupe rules.
- **Scale when:** CPU-saturated (fast; rarely the bottleneck).

### 5.6 `embed-worker` — chunking & vectors (×N, batching)
- Chunks with the structure-aware strategy (§13.1).
- Performs the chunk-hash diff, embeds only new/changed chunks **in batches of 32**, upserts vectors, retires superseded chunks in a single transaction.
- Model loaded once at process start (~90 MB resident, ~400 MB peak).
- **Scale when:** re-index backlog grows (e.g. after a mass recrawl).

**Why fetch and render are separate services** (the PDF asks this directly): they differ by **17× in memory** and by an order of magnitude in optimal concurrency. Fused, you'd either run 32 Chromiums (≈22 GB) or throttle HTTP to 2 concurrent (throwing away 90% of your crawl throughput). Separating them costs one extra queue name and one `docker-compose` block; it buys correct resource utilization and independent scaling. **This is the highest value-per-line decision in the architecture.**

---

# 6. End-to-End Workflow

**Phase 0 — Registration.** `POST /crawl` with seeds, depth, allow/deny patterns, render policy, politeness. API validates, creates a `crawl_jobs` row, enqueues seeds, returns `202 {job_id}`.

**Phase 1 — Frontier admission.** Canonicalize (lowercase host, strip default port, drop fragment, remove tracking params `utm_*`/`gclid`/`fbclid`/`ref`, sort query keys, resolve `.`/`..`, normalize trailing slash). `SETNX seen:{job}:{sha1(canonical)}` — atomic, so two workers racing the same URL produce exactly one fetch. Check `robots.txt` (fetched once per domain, cached in Redis 24 h, honoring `Crawl-delay` and `Sitemap`).

**Phase 2 — Politeness gate.** Token bucket per domain, implemented as a Redis Lua script (atomic across all workers regardless of host). If no token: `self.retry(countdown=computed_wait)` — **the worker returns to the pool rather than sleeping**. This is why 20 fetch workers on 1 domain don't waste 20 slots blocking.

**Phase 3 — Fetch.** Conditional GET. `304` → touch `last_seen`, recompute `next_crawl_at`, terminate cheaply (this *is* incremental crawling, F7). `200` → store raw + headers, compute `raw_hash`.

**Phase 4 — Render decision.** Route to `q.render` if: the site config demands it, OR the heuristic fires (extracted text < 500 chars while `<script>` bytes > 50% of the document, or a known SPA root like `<div id="root">` is present and empty). Heuristic result is cached per URL pattern so repeat crawls skip the double fetch.

**Phase 5 — Process.** Strip boilerplate → extract prose/tables/PDFs → normalize → validate → `clean_hash` → version decision → insert version + diff → enqueue links.

**Phase 6 — Index.** Chunk → hash-diff against prior version → embed only deltas → upsert vectors + `tsvector` → atomic activation swap.

**Phase 7 — Query.** Hybrid retrieve → RRF → diversity cap → rerank → prompt → stream → cite → trace.

**The complete happy path is 5 queue hops, each independently retryable, each idempotent.** Idempotency comes free because every write is keyed by a content hash: replaying any task is a no-op or an identical write.

---

# 7. Technology Selection Table

## 7.1 Programming language — **Python 3.12**

| | |
|---|---|
| **Selected** | Python 3.12 |
| **Alternatives** | Node.js/TypeScript, Go, Rust |
| **Why selected** | The RAG half of this assignment is *entirely* a Python ecosystem: `sentence-transformers`, `trafilatura` (best-in-class boilerplate removal, no JS equivalent of comparable quality), `tiktoken`, `pypdf`. The scraping half is fully served (`httpx`, `playwright` has first-class Python bindings, `selectolax`, `lxml`). Celery is the most battle-tested distributed task framework in any language. Python 3.12 specifically for faster startup and better error messages. Crucially: **you get to use one language for the entire backend.** In a 2-day build, a polyglot backend is a self-inflicted wound. |
| **Why alternatives rejected** | **Node/TS:** would force either an HTTP hop to a Python embedding sidecar or reliance on `transformers.js` (slower, weaker model selection) — a whole extra service or a quality regression, to gain nothing. **Go:** genuinely superior crawler concurrency, but has no usable local-embedding or boilerplate-extraction ecosystem; you'd write a Python sidecar anyway and lose the language-unity benefit. **Rust:** best runtime characteristics, worst 2-day velocity. Development speed is a stated constraint; Rust violates it. |

## 7.2 Backend framework — **FastAPI**

| | |
|---|---|
| **Selected** | FastAPI + Uvicorn |
| **Alternatives** | Flask, Django REST Framework, Litestar |
| **Why selected** | Native async (`/ask` awaits a multi-second LLM call without occupying a thread), Pydantic v2 request/response validation **which is the same library used for the F13 schema-validation requirement** — one validation system for the whole codebase, auto-generated OpenAPI + Swagger UI (a free, demo-able deliverable), native SSE for token streaming, and dependency injection that makes DB sessions and auth trivially testable. |
| **Why alternatives rejected** | **Flask:** sync by default; streaming an LLM response while serving other requests requires WSGI gymnastics; no built-in validation or OpenAPI. **Django REST:** brings an ORM, admin, migrations, and an app structure sized for a product, not a service — heavyweight for 9 endpoints, and its ORM's pgvector support is less direct than SQLAlchemy's. **Litestar:** technically excellent and arguably faster, but a smaller ecosystem means fewer answers when you're debugging at hour 30 of a 48-hour build. Community size *is* an engineering property under time pressure. |

## 7.3 Primary database — **PostgreSQL 16**

| | |
|---|---|
| **Selected** | PostgreSQL 16 |
| **Alternatives** | MongoDB, SQLite, MySQL |
| **Why selected** | The data is deeply relational: `domain → page → version → chunk`, with jobs and DLQ referencing pages. Version history demands transactional integrity — a partially-written version that has been marked active is a corrupt index. Postgres also gives, *in the same engine*: **pgvector** (F17), **`tsvector` full-text search** (F21 keyword search), **`JSONB`** for the flexible per-content-type payloads (F14), **`pg_trgm`** for fuzzy matching, and window functions that make version-diff queries one statement. Choosing Postgres is not choosing a database; it's declining to run three. |
| **Why alternatives rejected** | **MongoDB:** the schema-flexibility argument is weak here — `JSONB` covers it, and everything else about this data is relational. No transactional multi-document version swap without extra care, and Atlas Vector Search is a managed-only dependency that breaks local `docker compose` reproducibility. **SQLite:** single-writer; multiple worker containers writing concurrently is precisely the workload it's worst at. Disqualified by N1. **MySQL:** no first-class vector extension, weaker JSON and FTS. Strictly dominated. |

## 7.4 Vector store — **pgvector (inside PostgreSQL)**

| | |
|---|---|
| **Selected** | `pgvector` 0.7+, HNSW index, cosine distance |
| **Alternatives** | Qdrant, Chroma, FAISS, Pinecone, Weaviate |
| **Why selected** | **(1) No dual-write consistency problem.** In every alternative, "insert chunk row" and "insert vector" are two systems, so a crash between them orphans data and you must build reconciliation. With pgvector both happen in **one transaction** — the entire class of bug disappears. **(2) Hybrid search is one SQL query.** Vector KNN and BM25-style FTS join in a single statement with RRF computed in SQL. Cross-system, you'd query two databases and fuse in Python. **(3) Metadata filtering is just `WHERE`** — `is_active = true AND domain = 'x' AND version_no = latest` is a real requirement here (retired chunks must never surface) and it's native. **(4) Zero extra ops.** At the assignment's scale (~100k chunks) HNSW in Postgres returns in single-digit milliseconds. |
| **Why alternatives rejected** | **Qdrant:** genuinely excellent, and the right answer at 50M+ vectors. Here it adds a container, a client library, a second consistency domain, and a reconciliation job — to solve a scale problem you do not have. Adopting it would be optimizing for a résumé line over the system. **Chroma:** convenient prototyping, but weak concurrent-write story and not something I'd defend as production-realistic. **FAISS:** a *library*, not a service — in-process index means each worker holds its own copy with no shared updates. Structurally incompatible with distributed workers. **Pinecone:** managed-only. Breaks offline `docker compose up`, adds cost, adds a signup dependency for whoever grades this. Disqualified on reproducibility. **Weaviate:** heavy JVM-adjacent footprint, steepest learning curve of the group. |
| **Migration note** | The `VectorStore` interface (`upsert`, `search`, `retire`) is defined as a Protocol with a pgvector implementation. Swapping in Qdrant later is one new class. The architecture is not locked in — that's the point of §21. |

## 7.5 Queue / task framework — **Celery 5 on Redis**

| | |
|---|---|
| **Selected** | Celery 5.4, Redis broker + result backend |
| **Alternatives** | RQ, Dramatiq, RabbitMQ (raw), Kafka, BullMQ |
| **Why selected** | Celery gives, out of the box, essentially every fault-tolerance requirement in F11/F24: `acks_late` + `reject_on_worker_lost` (crash mid-task ⇒ redelivery — **this is literally requirement F11's "worker crash mid-task"**), `autoretry_for` with `retry_backoff` + `retry_jitter`, `max_retries`, per-task `time_limit`/`soft_time_limit`, named queues with per-queue worker pools (**the foundation of §5's role separation**), `countdown`/`eta` for politeness deferral, Beat for the scheduler, `on_failure` hooks for the DLQ, and Flower for a free live monitoring UI. Redis as broker (not RabbitMQ) because Redis is **already required** for rate limiting, dedupe sets, caching, and locks. One service, four jobs. |
| **Why alternatives rejected** | **RQ:** simpler, and I like it — but no built-in beat scheduler, weaker multi-queue routing, and no `acks_late` equivalent, which means a worker crash silently loses the task. That failure mode is explicitly graded. **Dramatiq:** cleaner API, genuinely good, but a smaller ecosystem and no Flower-equivalent; the monitoring UI is worth real demo points. **Raw RabbitMQ:** you'd hand-write retry/backoff/DLQ/scheduling — several hundred lines re-implementing Celery, badly, in a 2-day budget. **Kafka:** *explicitly rejected.* Kafka is a durable partitioned log for high-throughput streaming; this is task distribution with per-message retry and per-message ack. Kafka has no native per-message retry, no delayed delivery, no DLQ without extra topics and a bespoke consumer — the exact opposite of what a crawler needs. Plus a 1 GB JVM + coordination overhead. Wrong tool, expensively. **BullMQ:** Node-only; would require a second runtime. |
| **Note on `acks_late`** | It makes redelivery at-least-once, so tasks must be idempotent. Ours are, because every write is content-hash-keyed. This is called out explicitly because it's the kind of detail that separates a design from a diagram. |

## 7.6 Cache / coordination — **Redis 7**

| | |
|---|---|
| **Selected** | Redis 7 (AOF `everysec` persistence enabled) |
| **Alternatives** | Memcached, in-process caching, Postgres advisory locks |
| **Why selected** | Five jobs, one service: Celery broker/results; **atomic token-bucket rate limiting via Lua** (the only correct way to coordinate politeness across N independent workers); URL dedupe sets (`SETNX`); robots.txt + embedding cache with TTL; scheduler leader lock and circuit-breaker state. |
| **Why alternatives rejected** | **Memcached:** no Lua scripting (⇒ no atomic token bucket), no persistence, no data structures. Can't do 4 of the 5 jobs. **In-process caching:** each worker would hold its own token bucket ⇒ N workers ⇒ N× the intended request rate against a target site. That's not a performance bug, it's an **ethics violation** against F5. **Postgres advisory locks:** would work for the leader lock, but adds DB load on the hot path and can't do TTL caching. |

## 7.7 HTTP client — **httpx**

| | |
|---|---|
| **Selected** | `httpx` with `AsyncClient`, HTTP/2 enabled, connection pooling |
| **Alternatives** | `requests`, `aiohttp`, `curl_cffi` |
| **Why selected** | Sync and async in one API (workers use sync-with-gevent; the API service uses async — same library, same mental model), HTTP/2 support, first-class timeout granularity (connect/read/write/pool separately — essential for correctly classifying timeout failures), and clean transport-level retry hooks. |
| **Why alternatives rejected** | **`requests`:** no async, no HTTP/2, in maintenance mode. **`aiohttp`:** async-only and a clunkier API; forces async everywhere including Celery tasks where it buys nothing. **`curl_cffi`:** its selling point is TLS-fingerprint impersonation to evade bot detection — which is **directly contrary to the assignment's ethics requirement (F5, N7)**. Rejected on principle, not just on complexity. |

## 7.8 JavaScript rendering — **Playwright (Chromium)**

| | |
|---|---|
| **Selected** | Playwright, Chromium only, official Python image base |
| **Alternatives** | Selenium, Puppeteer, Splash, requests-html |
| **Why selected** | Auto-waiting (eliminates the `sleep(3)` flakiness that plagues Selenium scripts), `wait_for_selector` / `wait_for_load_state("networkidle")` as first-class primitives, resource blocking (`route.abort()` on images/fonts/media — a **3–5× render speedup**, one of the highest-leverage optimizations in the system), browser contexts for cheap isolation, and Microsoft-maintained Docker images with browsers pre-installed (saving 20 minutes of Dockerfile debugging you don't have). |
| **Why alternatives rejected** | **Selenium:** requires a separate WebDriver process, slower, no auto-waiting, notoriously flaky in containers. **Puppeteer:** Node-only. **Splash:** effectively unmaintained, Lua scripting API. **requests-html:** abandoned. |

## 7.9 Should Playwright handle *all* scraping? — **No. Explicitly rejected.**

This is one of the questions asked directly, so it gets its own decision.

**Decision: hybrid, with HTTP-first and rendering as an escalation.**

| Approach | Time for 1,000 static pages | Memory | Verdict |
|---|---|---|---|
| Playwright for everything | ~50 min | ~700 MB/worker | Rejected |
| httpx-first, render on demand | ~4 min | ~40 MB/worker | **Selected** |

Rendering every page is **10–15× slower and ~17× more memory-hungry** for zero benefit on static HTML. It would also make requirement F9 (demonstrate horizontal scaling) far less impressive, because you'd be memory-bound long before you were throughput-bound. The escalation path is: config flag → heuristic → cached decision per URL pattern.

## 7.10 HTML parsing — **selectolax + BeautifulSoup, deliberately both**

| | |
|---|---|
| **Selected** | `selectolax` (Modest, C) for high-volume link/selector extraction; **BeautifulSoup4 (lxml backend)** for table extraction and messy-HTML recovery; **`trafilatura`** for main-content/boilerplate removal |
| **Alternatives** | BeautifulSoup alone, lxml alone, `readability-lxml`, regex |
| **Why selected** | Three different jobs, three right tools: `selectolax` parses **~10× faster** than BeautifulSoup, which matters when you're parsing 1,000 pages — it handles the hot path (link discovery, CSS selectors). BeautifulSoup handles nested/malformed tables where its tree-navigation API is dramatically more ergonomic, and its tolerance of broken markup is better than raw lxml. `trafilatura` is a research-grade boilerplate remover that consistently beats hand-written heuristics and `readability` in published benchmarks — it directly satisfies F12 and would take you a full day to approximate by hand. |
| **Why "should BeautifulSoup be used?" → yes, but not everywhere** | Using BS4 for everything is the common student choice and it's a measurable throughput mistake at 1,000+ pages. Using it *only* where its API earns its cost is the correct engineering answer, and it's a good thing to be able to defend verbally. |
| **Why alternatives rejected** | **lxml alone:** fast but its API is unpleasant for irregular tables, and it's stricter with malformed HTML. **`readability-lxml`:** older, tuned for news articles, worse on documentation and listing pages. **Regex:** parsing HTML with regex is a defect, not a technique. |

## 7.11 Embedding model — **BAAI/bge-small-en-v1.5, local**

| | |
|---|---|
| **Selected** | `BAAI/bge-small-en-v1.5` (384-dim, 33M params) via `sentence-transformers`; **plus** `cross-encoder/ms-marco-MiniLM-L-6-v2` for reranking |
| **Alternatives** | OpenAI `text-embedding-3-small`, `all-MiniLM-L6-v2`, `bge-base`, Cohere Embed |
| **Why selected** | **Free and offline** — you will re-index thousands of chunks repeatedly during a 2-day build; an API-metered embedder makes iteration cost money and adds network latency to your inner loop. **Deterministic** — same input, same vector, forever, which makes the F23 retrieval-quality evaluation reproducible. **384 dims** — a quarter the storage and materially faster HNSW than 1536-dim, at a small quality cost that is invisible at this corpus size. **Strong MTEB scores** for its size, and asymmetric query/passage prefixes (`"Represent this sentence for searching relevant passages: "`) give a real retrieval boost for free. **CPU-viable:** ~800 chunks/sec batched. |
| **Why alternatives rejected** | **OpenAI `text-embedding-3-small`:** marginally better quality, but introduces per-reindex cost, network dependency, rate limits, and a hard requirement that the grader has an API key to reproduce your results. **`all-MiniLM-L6-v2`:** the default everyone reaches for; `bge-small` beats it on MTEB at the same dimensionality. Choosing the better model at equal cost is free credit for "didn't just pick the popular one." **`bge-base`/Cohere:** 3× slower / paid, for gains you cannot measure on this corpus. |
| **Why a reranker at all** | A cross-encoder scores query–passage *pairs* jointly rather than comparing independent vectors, typically lifting precision@5 by 10–20 points. It's ~80 MB, runs in ~50 ms for 30 candidates, and it is the cheapest available quality win in the entire RAG pipeline. It's also the thing that makes your F23 numbers look good. |

## 7.12 LLM — **provider adapter; default Claude Haiku or GPT-4o-mini; Ollama fallback**

| | |
|---|---|
| **Selected** | A thin `LLMProvider` Protocol (`complete`, `stream`) with three implementations: Anthropic, OpenAI, Ollama. Provider chosen by env var. |
| **Alternatives** | Hard-code one API; local-only via Ollama; LangChain's abstraction layer |
| **Why selected** | Hosted small models give **fast, reliable, high-quality grounded answers with excellent instruction-following for citation markers** — which matters because F21 requires citations and weak models produce malformed ones. The adapter is ~40 lines and provides two concrete benefits: (1) **the grader can run the system with no API key** by switching to Ollama + `llama3.1:8b`; (2) you are not blocked if a key expires or rate-limits at hour 40. |
| **Why alternatives rejected** | **Hard-coding one provider:** creates a single point of failure on a demo deadline, and breaks offline reproducibility. **Ollama-only:** an 8B model is meaningfully worse at multi-source synthesis and at emitting well-formed `[n]` citations; also needs ~6 GB RAM, which competes with your Chromium workers on a laptop. Good as a fallback, not as a default. **LangChain:** *explicitly rejected* — see §7.18. |

## 7.13 Frontend — **React 18 + Vite + TypeScript + Tailwind**

| | |
|---|---|
| **Selected** | React 18, Vite, TypeScript, Tailwind CSS, TanStack Query |
| **Alternatives** | Next.js, Vue, Svelte, server-rendered Jinja templates |
| **Why selected** | This is an **authenticated internal tool with zero SEO requirement** — a client-rendered SPA is the correct shape. Vite gives sub-second HMR (matters at hour 35). TypeScript types generated from the FastAPI OpenAPI schema means the frontend and backend contracts cannot silently drift. TanStack Query handles polling the crawl-progress endpoint, caching, and loading states — removing perhaps 200 lines of hand-rolled state management. Tailwind gets you a presentable UI without a design system, which is exactly the right trade for a demo video. |
| **Why alternatives rejected** | **Next.js:** SSR, file-based routing, server components, and a Node server you'd have to containerize — all overhead for a tool with no SEO need and no server-side rendering benefit. Adds a whole runtime to the deployment for nothing. **Vue/Svelte:** both fine; React chosen for ecosystem depth when debugging under time pressure. **Jinja templates:** would fail F22's spirit (a framework is requested) and make the streaming `/ask` view painful. |

## 7.14 Containerization — **Docker + Docker Compose**

| | |
|---|---|
| **Selected** | Docker, multi-stage builds, one shared backend image, Compose profiles |
| **Alternatives** | Kubernetes / k3s, Podman, Nomad, bare processes |
| **Why selected** | Satisfies N2 directly. **One image, many roles** — build once (~90 s), run six ways, and `docker compose up --scale fetch-worker=8` is a literal one-command demonstration of requirement F9. Compose handles health checks, dependency ordering, and restart policies, which covers the "graceful recovery" demo (F24) without any orchestration platform. |
| **Why alternatives rejected** | **Kubernetes: explicitly and emphatically rejected.** It would add manifests, a local cluster, an ingress controller, storage classes, and a service mesh's worth of debugging — plausibly a full day of the two available — to solve problems (multi-host scheduling, self-healing across nodes, rolling deploys) that a single-host demo does not have. Compose already gives restart-on-crash. K8s here is complexity as decoration. I'd mention it in §21 as the migration path, and that's the correct place for it. **Podman/Nomad:** fine, less ubiquitous, more explaining. |

## 7.15 CI/CD — **GitHub Actions**

| | |
|---|---|
| **Selected** | GitHub Actions: `ruff check` + `ruff format --check` + `mypy` + `pytest` (with Postgres/Redis service containers) + `docker build` + frontend `tsc` & `vitest` |
| **Alternatives** | GitLab CI, CircleCI, Jenkins, pre-commit only |
| **Why selected** | Directly satisfies N3. Zero-config on GitHub, free for public repos, service containers make integration tests against a *real* Postgres+pgvector trivial (no mocking the database — testing against SQLite would test nothing, since pgvector and `tsvector` don't exist there). Build-caching keeps the pipeline under 3 minutes. A green badge in the README is a cheap, visible quality signal. |
| **Why alternatives rejected** | **GitLab CI:** equivalent quality, but the repo is on GitHub. **Jenkins:** a server to host and maintain — absurd here. **Pre-commit only:** runs locally, doesn't satisfy "runs automatically on each push." |

## 7.16 Testing — **pytest + respx + Vitest**

| | |
|---|---|
| **Selected** | `pytest` + `pytest-asyncio`, `respx` (httpx mocking), `testcontainers` or CI service containers for real Postgres, **a local static fixture site served by nginx** for end-to-end crawl tests, `factory-boy` for fixtures, Vitest + Testing Library on the frontend |
| **Alternatives** | unittest, mocking the DB, hitting live sites in tests, no tests |
| **Why selected** | The **local fixture site** is the key idea: a small `tests/fixtures/site/` with static pages, a paginated listing, a JS-rendered page, and a table — served by nginx in Compose. This makes end-to-end crawl tests **fast, deterministic, offline, and ethically clean** (you are not hammering a third party from CI). Testing against a real Postgres is mandatory because half the logic is SQL, pgvector, and `tsvector`. |
| **Test priorities under time pressure** (be honest — you have 2 days): 1. URL canonicalization & dedupe (pure, high bug density, 20 lines of test). 2. Version-change detection (the trickiest state machine). 3. Chunking boundaries. 4. Retry/DLQ transitions. 5. Retrieval integration. 6. API contract smoke tests. Target ~60% coverage on `frontier/`, `versioning/`, `indexing/`; less elsewhere. **A defensible, targeted test suite beats a padded one.** |
| **Why alternatives rejected** | **Mocking the DB:** would mock away the pgvector and FTS behavior that is most likely to be wrong. **Live-site tests:** flaky, slow, and an ethics problem in CI. |

## 7.17 Monitoring — **Flower + `/stats` + structured logs. Prometheus optional.**

| | |
|---|---|
| **Selected** | **Flower** (live Celery queue depths, worker roster, task history — one Compose line, zero code), **structlog** JSON logs with a `trace_id` propagated from API → task → subtask, and a **`GET /stats`** endpoint backed by the scheduler's roll-up table, which powers the UI dashboard *and* produces the numbers for the F9 scaling benchmark |
| **Alternatives** | Prometheus + Grafana, OpenTelemetry + Jaeger, Datadog, nothing |
| **Why selected** | This is the **justified** monitoring the prompt asks for. Flower is free and visually demonstrates distribution in the video: watch 8 workers appear, watch queue depth drain faster. `/stats` gives pages/min, error rate, DLQ depth, p50/p95 fetch latency, and versions created — the exact evidence F9 requires. Trace IDs turn a multi-hop async pipeline from undebuggable into debuggable, which pays for itself within hours. |
| **Why alternatives rejected** | **Prometheus + Grafana: rejected as a requirement, offered as a stretch goal.** Two more containers, a scrape config, and dashboard JSON — perhaps 2–3 hours — to produce charts that `/stats` + a small Recharts component already produce from data you're storing anyway. If Day 2 runs ahead of schedule, adding `prometheus-client` and a `/metrics` endpoint is ~30 minutes and I'd take it then. **OpenTelemetry/Jaeger:** distributed tracing across 6 roles is genuinely useful at 50 services; here `trace_id` in logs gets you 80% of the value for 2% of the effort. **Datadog:** paid, external. |

## 7.18 Explicitly rejected technologies

| Rejected | Why |
|---|---|
| **Kubernetes** | ~1 day of the 2-day budget to solve multi-host scheduling problems a single-host demo does not have. Compose already restarts crashed containers. §21 material. |
| **Kafka** | No native per-message retry, no delayed delivery, no DLQ without bespoke topics and consumers. It is a log, not a task queue. Plus JVM overhead. Wrong tool. |
| **Elasticsearch** | Postgres `tsvector` + `pg_trgm` + `ts_rank` covers the keyword-search requirement (F21) completely at this scale. ES adds a JVM, a cluster, an index-mapping lifecycle, and a **second copy of all your text to keep in sync**. Classic complexity without value. |
| **A separate vector DB** | See §7.4 — reintroduces the dual-write consistency problem pgvector eliminates. |
| **LangChain / LlamaIndex** | The RAG pipeline here is: embed query → hybrid SQL query → rerank → format prompt → call LLM. That's ~150 lines you fully understand and can debug. LangChain replaces it with ~10 lines you can't debug, plus a large dependency tree, frequent breaking changes, and leaky abstractions that obscure exactly the design decisions this assignment is grading you on. **Writing it yourself is the deliverable.** |
| **Service mesh (Istio/Linkerd)** | mTLS and traffic shaping between 6 containers on one Docker network. Pure ceremony. |
| **Separate repos per service** | Would multiply CI config, dependency management, and cross-cutting refactor cost by 6, for zero benefit at 1 developer. |
| **gRPC between components** | Components communicate via the queue and the DB, not RPC. There is nothing to gRPC. |
| **Proxy rotation / TLS fingerprint evasion** | Directly contradicts F5/N7. The correct response to a block is to back off, not to disguise yourself. This is a *stated ethical position*, not a capability gap. |
| **Nginx/Traefik reverse proxy** | Vite dev-proxies to the API in development; a single Compose port mapping suffices in the demo. Add at deployment time. |
| **Alembic migrations** | Borderline. For a 2-day greenfield build, `SQLAlchemy.metadata.create_all()` plus a versioned `schema.sql` is enough, and Alembic's autogenerate on a schema you're changing hourly costs more than it saves. **Add Alembic at the first real deployment** — noted in §21. Justified because there is no production data to migrate. |

---

# 8. Database Design

Entities only, as instructed — no DDL.

### `domains`
Per-host crawl policy and live state. `host` (unique), `robots_txt` (cached body), `robots_fetched_at`, `crawl_delay_seconds`, `max_rps`, `max_concurrency`, `render_policy` (`never|auto|always`), `user_agent`, `is_blocked`, `breaker_state`, `breaker_opened_at`, `consecutive_failures`, `tos_reviewed_at`, `tos_notes`.
*Why an entity and not config:* politeness and circuit-breaker state must be **shared across all worker containers**. Hot fields are mirrored in Redis for speed; Postgres is the durable record.

### `crawl_jobs`
One user-initiated crawl. `id`, `name`, `seed_urls[]`, `allow_patterns[]`, `deny_patterns[]`, `max_depth`, `max_pages`, `render_policy`, `status` (`queued|running|paused|completed|failed`), counters (`discovered`, `fetched`, `skipped_robots`, `unchanged`, `changed`, `failed`, `dead_lettered`), `started_at`, `finished_at`.
*Why:* powers `/jobs/{id}` progress, the UI dashboard, and the F9 benchmark comparison.

### `pages`
The **identity** of a URL — mutable crawl state, no content. `id`, `job_id`, `domain_id`, `url`, `canonical_url`, `url_hash` (unique per job, the dedupe key), `depth`, `discovered_from_page_id`, `first_crawled_at`, `last_crawled_at`, `last_changed_at`, `next_crawl_at`, `crawl_interval_seconds`, `etag`, `last_modified`, `http_status`, `content_type`, `current_version_id`, `state`, `consecutive_failures`.
*Design note:* separating mutable page state from immutable content is what makes versioning clean — a recrawl updates `pages` in place and only ever **appends** to `page_versions`.

### `page_versions` — append-only, never updated
`id`, `page_id`, `version_no` (monotonic per page), `raw_hash`, `clean_hash`, `raw_html` (or object-store key), `title`, `clean_text`, `structured_data` (JSONB: headings tree, tables, metadata, links), `word_count`, `language`, `diff_from_previous` (unified diff), `change_ratio` (0–1), `fetched_at`, `is_active`.
*Satisfies F15 directly.* A row is written **only when `clean_hash` differs from the current version** — this is the difference between a version history and a log of identical snapshots. Exactly one active version per page.
*Storage note:* `raw_html` in a `TEXT`/`BYTEA` column is fine at this scale (1,000 pages × ~100 KB ≈ 100 MB) and keeps everything in one system. §21 moves it to S3/MinIO.

### `documents`
Non-HTML artifacts discovered on pages — satisfies the "linked documents" half of F14. `id`, `page_version_id`, `url`, `doc_type` (`pdf|csv|txt`), `content_hash`, `extracted_text`, `page_count`, `extraction_status`.

### `chunks` — the retrieval unit
`id`, `page_version_id`, `page_id` (denormalized for fast filtering), `chunk_index`, `chunk_hash`, `content_type` (`prose|table|list|code|document`), `text`, `token_count`, `heading_path` (e.g. `"Guide > Install > Docker"` — prepended to the embedded text for context), `char_start`/`char_end` (for UI highlighting), `embedding vector(384)`, `tsv tsvector` (generated column), `is_active`, `created_at`.
*Indexes:* HNSW on `embedding` (cosine, `m=16`, `ef_construction=64`), GIN on `tsv`, B-tree on `(page_id, is_active)`, unique on `(page_version_id, chunk_index)`.
*Why `chunk_hash`:* it is the entire mechanism behind incremental re-embedding (§12.4). Without it, every page change re-embeds every chunk.

### `dead_letters`
`id`, `task_name`, `payload` (JSONB — everything needed to replay), `url`, `domain_id`, `job_id`, `error_type`, `error_message`, `traceback`, `attempts`, `first_failed_at`, `last_failed_at`, `status` (`open|requeued|resolved|ignored`), `resolved_at`.
*Satisfies F11's dead-letter requirement, and makes it inspectable and replayable via API — which is what distinguishes a DLQ from a log file.*

### `qa_traces`
`id`, `query`, `retrieved_chunk_ids[]`, `rerank_scores[]`, `used_chunk_ids[]`, `answer`, `citations` (JSONB), `model`, `latency_ms`, `token_counts`, `created_at`.
*Why:* observability for the RAG path, plus it becomes free evaluation data and a "recent questions" UI panel.

### `eval_runs`
`id`, `run_at`, `golden_set_version`, `recall_at_5`, `mrr`, `hit_rate`, `mean_latency_ms`, `config` (JSONB: model, chunk size, k, reranker on/off).
*Satisfies F23 — retrieval quality becomes a tracked time series, not an anecdote. Lets you show that adding the reranker improved Recall@5 from X to Y, which is a genuinely strong thing to say in the video.*

### Relationships

```
domains ─1:N─ pages ─1:N─ page_versions ─1:N─ chunks
   │                            └─1:N─ documents
   └─1:N─ dead_letters
crawl_jobs ─1:N─ pages
```

---

# 9. Queue Design

## 9.1 Topology — four work queues + one DLQ

| Queue | Consumer | Pool / concurrency | Rationale |
|---|---|---|---|
| `q.fetch` | fetch-worker | gevent, 16–32 | Pure network wait. High concurrency is free. |
| `q.render` | render-worker | prefork, 2 | Each task holds a Chromium page. Memory-bound. |
| `q.process` | process-worker | prefork, 4 | CPU-bound parsing. Match core count. |
| `q.embed` | embed-worker | prefork, 2 | Model in memory; batch internally rather than parallelize. |
| `q.dlq` | (not consumed) | — | Terminal store; drained via API. |

**Priority within `q.fetch`:** Redis broker supports priorities. Seed URLs and user-initiated recrawls get priority 9; discovered links get 5; scheduled recrawls get 1. This prevents a background recrawl sweep from starving an interactive crawl the user just started and is watching in the UI.

## 9.2 Why not one queue

A single queue forces one worker pool with one concurrency setting and one memory profile. At concurrency 16 you'd run 16 Chromiums (≈11 GB). At concurrency 2 you'd cripple HTTP throughput. **Separate queues is the mechanism by which "scale the bottleneck" becomes possible**, and it is the concrete answer to "is this genuinely distributed or just multiprocessing?"

## 9.3 Message design

Payloads carry **IDs and hashes, never content**. A fetch task is `{page_id, url, job_id, attempt, trace_id}` — a few hundred bytes. Content moves through Postgres. Consequences: the broker stays small and fast, Redis memory is bounded and predictable, and messages remain replayable long after they were produced.

## 9.4 Delivery semantics

`acks_late=True` + `reject_on_worker_lost=True` ⇒ **at-least-once**. A `SIGKILL`ed worker's in-flight task is redelivered when its visibility timeout expires. This is exactly the "worker crash mid-task" scenario in F11, and it is handled by configuration rather than code — which is the right kind of answer.

At-least-once requires idempotency. Ours is structural: every write is keyed by content hash (`raw_hash`, `clean_hash`, `chunk_hash`), so a duplicate execution produces an identical row or a no-op. **No task in this system has a side effect that isn't hash-keyed** — that invariant is worth stating explicitly in the report.

**Visibility timeout must exceed the longest task.** Set to 600 s against a 300 s render `time_limit`; otherwise a slow render gets redelivered while still running, and you get duplicate work that looks like a heisenbug.

## 9.5 Politeness without blocking (the important detail)

Naive: worker checks rate limit, sleeps until a token is free. With 20 workers on one domain, 19 slots sleep. Throughput collapses.

**Ours:** if `token_bucket.try_acquire(domain)` fails, the task raises `Retry(countdown=wait_time)`. The worker immediately returns to the pool and picks up work for a *different* domain. The deferred task reappears when a token is actually available.

The token bucket is a **Redis Lua script** — atomic across all workers on all hosts. This is the correct primitive; a Python-side `GET`/`SET` pair races and silently exceeds your configured rate, which is an ethics failure, not just a bug.

---

# 10. Worker Design

## 10.1 Lifecycle contract

Every worker: starts → connects to Redis/Postgres → registers with a heartbeat → consumes its queue → on `SIGTERM`, **stops accepting new tasks, finishes in-flight work within a grace period, then exits** (graceful drain). On `SIGKILL`, in-flight tasks are redelivered by the broker.

`--max-tasks-per-child`: 1,000 for fetch, **50 for render** (Chromium leaks; recycling the process is the pragmatic fix), 200 for embed.

## 10.2 Statelessness — the non-negotiable invariant

A worker holds **no durable state**. Everything it needs comes from the task payload or shared services. Consequences that map directly to the requirements:
- Any worker can process any task on its queue ⇒ N1 (genuinely distributed, not just multiprocess).
- Killing a worker loses nothing ⇒ F24 (graceful recovery).
- Adding a worker requires no rebalancing, no partition assignment, no coordination ⇒ F9 (horizontal scaling is `--scale N`).

The only in-memory state is a *cache* (embedding model weights, Playwright browser, HTTP connection pool) — reconstructible on start, never authoritative.

## 10.3 Task chaining

Workers don't call each other. Each task **ends by enqueueing the next stage**, decided by result:

```
fetch → (304)      → done
      → (render)   → render → process → embed → done
      → (2xx html) → process → embed → done
      → (unchanged)→ done
      → (fail)     → retry ×N → dead_letter
```

Each hop is an independent retry boundary. An embedding failure never re-fetches the page — the content is already durably in Postgres. **This is the practical payoff of asynchronous, queue-decoupled processing**, and it's the direct answer to "should processing be synchronous or asynchronous?"

## 10.4 "Should processing be synchronous or asynchronous?" — **Asynchronous, decisively**

| | Synchronous (fetch→parse→embed in one task) | Asynchronous (this design) |
|---|---|---|
| Retry granularity | Embedding fails ⇒ refetch the page (wasteful, and impolite to the target site) | Retry only the failed stage |
| Resource matching | One pool must fit Chromium *and* the embedding model | Each stage sized independently |
| Scaling | Scale everything to fix one bottleneck | Scale the actual bottleneck |
| Task duration | 30 s+ ⇒ long visibility timeouts ⇒ slow crash recovery | 1–5 s ⇒ fast redelivery |
| Failure blast radius | One failure kills all downstream work | Contained to one stage |

The only cost is end-to-end latency (a few queue hops), which is irrelevant for a batch crawler.

## 10.5 Concurrency model per role

- **fetch:** gevent (`-P gevent -c 32`). httpx is monkey-patchable; 32 concurrent sockets in one process at ~40 MB total is dramatically more efficient than 32 processes.
- **render:** prefork (`-P prefork -c 2`). Chromium is not greenlet-friendly and process isolation contains its crashes.
- **process / embed:** prefork. CPU-bound work needs real parallelism (the GIL makes threads useless here).

Choosing the pool per role is only possible *because* the queues are separate — this is the second dividend of §9.2.

---

# 11. Scraping Pipeline

## 11.1 URL canonicalization (before anything else)

Lowercase scheme+host, strip default ports, remove fragments, drop tracking params (`utm_*`, `gclid`, `fbclid`, `ref`, `source`), sort remaining query params, resolve `.`/`..`, normalize trailing slash by convention, decode unnecessary percent-encoding, apply `<link rel="canonical">` when present.

**Why first:** every dedupe, politeness, and version decision keys off the canonical form. Get this wrong and you crawl `?utm_source=twitter` variants as distinct pages, inflate your page count, and pollute the vector index with duplicates. It is 40 lines of code with outsized consequences — and it is the single most common defect in student crawlers.

## 11.2 robots.txt (F5)

Fetched once per host, parsed with `urllib.robotparser` (extended for `Crawl-delay` and `Sitemap`), cached 24 h in Redis and durably in `domains`. Checked **before** every request against the configured user-agent. Disallowed URLs increment `skipped_robots` and are recorded — visibly, in the UI — because "we skipped 47 URLs due to robots.txt" is the evidence that turns a compliance *claim* into a compliance *demonstration* (N7). `Crawl-delay`, when present, **overrides** the configured rate limit if it is more restrictive. Sitemaps are used as an additional seed source, which is both polite and efficient.

## 11.3 Politeness (F5)

Per-domain token bucket (default 1 rps, 2 burst; configurable per domain, never overriding a stricter `Crawl-delay`), per-domain max concurrency, a descriptive `User-Agent` with a contact URL, and full honoring of `Retry-After` on 429/503. Rate limiting is **per-domain, globally coordinated in Redis** — so scaling from 2 to 20 workers does not increase load on any target site by one request. That property is worth stating explicitly in the ethics note.

## 11.4 Fetch

Conditional GET with stored validators; timeouts `connect=10s / read=30s / total=60s`; `max_redirects=5` with the final URL re-canonicalized and re-checked against robots; content-type gating (HTML/PDF/text only); a 10 MB body cap with streaming abort; `Accept-Encoding: gzip, br`.

## 11.5 Render escalation

Triggered by config, or by heuristic (extracted text < 500 chars while script bytes > 50%, or an empty SPA root element). The decision is cached per URL pattern so subsequent crawls of the same site section skip the wasted first fetch.

**Render recipes** (per-site, declarative YAML — not code):
```yaml
quotes.toscrape.com:
  strategy: infinite_scroll
  scroll_pause_ms: 500
  max_scrolls: 40
  stability_checks: 3        # stop when height unchanged 3× in a row
  wait_for: ".quote"
docs.example.com:
  strategy: wait_selector
  wait_for: "main article"
  block_resources: [image, font, media, stylesheet]
```
Declarative recipes mean adding a fourth site is a config change, not a code change — which is exactly the modularity the constraints ask for.

## 11.6 Pagination & scale (F3)

Three strategies, tried in order: (1) `<link rel="next">` — the correct, standards-based approach; (2) CSS selector for a "next" control, from site config; (3) URL-pattern enumeration (`?page=N`) with stop-on-empty. Infinite scroll is handled by the render recipe above. Every discovered page enters the frontier as an ordinary URL, so **pagination costs the architecture nothing** — the queue naturally parallelizes across pages, which is precisely how you reach 1,000 pages quickly enough to demo F9.

## 11.7 Failure classification (F11)

| Class | Examples | Response |
|---|---|---|
| Transient network | timeout, connection reset, DNS temp fail | Retry, exponential backoff + jitter, max 5 |
| Server transient | 500, 502, 503, 504 | Retry, backoff, max 5 |
| Throttling | 429, 503 + `Retry-After` | Retry honoring `Retry-After`; **halve the domain's rate limit**; max 8 |
| **IP block** | 403 streak, CAPTCHA page detected | **Open circuit breaker for the domain (15 min)**; requeue all its tasks with countdown; alert |
| Permanent client | 404, 410, 401 | **No retry.** Mark page `gone`. Retrying a 404 is pointless load. |
| Parse failure | malformed HTML, extraction returns nothing | 1 retry, then dead-letter (likely a code bug, not a transient fault) |
| Worker crash | SIGKILL, OOM | Broker redelivers via `acks_late` — no application code involved |

**Distinguishing permanent from transient failures is the core of a good retry policy.** Retrying everything 5 times wastes 5× the load on a site that is telling you the page doesn't exist — the opposite of polite.

## 11.8 Circuit breaker (the IP-block scenario, F11)

Per domain, in Redis. **Closed** → normal. After 5 consecutive hard failures (403/429/timeout) → **Open**: all tasks for that domain immediately requeue with a 15-minute countdown; no sockets open. After the cooldown → **Half-open**: allow 1 probe. Success → Closed, rate limit restored gradually. Failure → Open again with doubled cooldown.

This is the *right* response to a block: back off and wait. Rotating proxies or spoofing fingerprints would be the wrong response, and I'm rejecting it on ethical grounds (N7), not capability grounds.

## 11.9 Deduplication (F6) — three layers

| Layer | Mechanism | Catches |
|---|---|---|
| **1. URL** | Canonical URL → SHA-1 → Redis `SETNX` per job | Same page reached by many links; tracking-param variants |
| **2. Exact content** | `raw_hash` = SHA-256 of normalized body (whitespace-collapsed, dynamic timestamps/nonces stripped) | Mirrors, aliases, print views, and **unchanged pages on recrawl** |
| **3. Near-duplicate** | SimHash (64-bit) over shingles; Hamming distance ≤ 3 ⇒ near-dupe | Boilerplate-heavy pages, minor template drift, paginated re-renders of the same content |

Layers 1 and 2 are essential and cheap. Layer 3 is a **stretch goal**: it's genuinely valuable for index quality (near-duplicate chunks flooding retrieval results is a real RAG failure mode) but costs ~1 hour, so it ships only if Day 2 is on schedule. Being explicit about what's optional is part of an honest 2-day plan.

## 11.10 Incremental crawling (F7)

Three tiers, cheapest first:

1. **HTTP conditional GET.** `If-None-Match` / `If-Modified-Since`. A `304` costs ~200 bytes and terminates immediately. **The cheapest possible correct answer**, and the one most implementations skip.
2. **Raw hash comparison.** No validators? Fetch, hash, compare to the current version. Identical ⇒ stop before parsing.
3. **Clean hash comparison.** Raw differs (rotating ad IDs, CSRF tokens, "last updated" timestamps) but extracted content is identical ⇒ **no new version**. This tier is what prevents version-history spam, and it's the one that makes the feature actually usable.

**Adaptive scheduling:** `next_crawl_at` shrinks for volatile pages and grows for stable ones (clamped `[1h, 30d]`). Free, and it's what real crawlers do.

---

# 12. Processing Pipeline

## 12.1 Boilerplate removal (F12)

`trafilatura` as primary (research-validated main-content extraction), with a fallback chain: if it returns < 200 chars, try a structural heuristic (`<main>` / `<article>` / highest text-density block); if that fails, take `<body>` minus `<nav>/<header>/<footer>/<aside>/<script>/<style>/<form>`. Always strip scripts, styles, comments, SVG, and tracking pixels. Preserve heading hierarchy — it feeds the chunker.

## 12.2 Multi-content-type extraction (F14)

| Type | Extraction | Storage |
|---|---|---|
| **Prose** | `trafilatura`, heading tree preserved | `clean_text` + heading path per block |
| **Tables** | BS4 → **Markdown pipe tables**; header detection; colspan/rowspan flattening; tables > 50 rows split into chunks with the header repeated | `structured_data.tables[]`, chunked as `content_type='table'` |
| **Linked documents** | Same-domain PDFs, depth-1 only, ≤ 10 MB; `pypdf` text extraction | `documents` rows, chunked like prose |
| **Metadata** | OpenGraph, JSON-LD, `<meta>`, author, publish date | `structured_data.meta` |
| **Lists** | Preserved as structure, not flattened prose | `content_type='list'` |
| **Code blocks** | `<pre>/<code>` preserved verbatim, never re-wrapped | `content_type='code'` |

**Why Markdown for tables:** embedding models are trained on Markdown; a pipe table retains row/column relationships in a form the model can actually use. Embedding raw `<table>` HTML wastes tokens on tags; flattening to prose destroys the relationships entirely. This is a small decision with a large retrieval-quality effect, and it's a good one to call out in the video.

## 12.3 Normalization & schema validation (F13)

Every extracted page is validated against a **Pydantic v2 model** before it touches the database: required fields, types, URL format, ISO-8601 dates, language code, non-empty text with a minimum length, bounded field sizes. Validation failures dead-letter with the offending payload attached, so they're debuggable rather than silently dropped.

Using Pydantic here — the same library FastAPI already uses for the API layer — means **one validation system, one set of models, one mental model** across the whole codebase. That is exactly the kind of leverage that "prefer simplicity with excellent architecture" is asking for.

## 12.4 Versioning (F15)

Append-only. `INSERT` a new `page_versions` row only when `clean_hash` differs from the current active version. Store `version_no = previous + 1`, a unified diff against the previous version, and `change_ratio`. Set the new version active and the old one inactive **in one transaction**, so no query ever sees zero or two active versions.

Retention: keep all versions during the assignment (the corpus is small and the history is a *demo feature*). §21 adds a policy (keep last N + monthly snapshots).

**Answering "how should embeddings be updated after page changes?"** — this is the mechanism, and it deserves to be spelled out:

```
old chunk hashes: [h1, h2, h3, h4, h5]
new chunk hashes: [h1, h2, h9, h4, h5]      ← one paragraph edited
                          ▲
result:  h1,h2,h4,h5 → COPY vector rows to the new version (no embedding call)
         h9          → EMBED (1 call)
         h3          → RETIRE (is_active = false)
```

A one-paragraph edit on a 40-chunk page triggers **1 embedding, not 40** — a 97% reduction in re-index cost. All of it happens in a single transaction, so retrieval never observes a partially-indexed version. This is perhaps the most "production-inspired" component in the system and it costs roughly 60 lines.

**Why retire rather than delete:** old chunks remain queryable for historical/audit views and version-diff UI, and soft-delete makes the activation swap a single `UPDATE` rather than a delete-then-insert race.

---

# 13. RAG Pipeline

## 13.1 Chunking strategy (F16) — structure-aware, token-bounded, overlapped

Naive fixed-length splitting severs sentences and tables mid-structure, producing chunks that embed poorly and read badly when cited. The strategy here, in order:

1. **Split on document structure first** — heading boundaries (`h1`–`h3`), then paragraphs. Structure is a *semantic signal the author already provided*; ignoring it and re-deriving meaning statistically is wasted effort.
2. **Never split atomic units** — a table, a code block, or a list stays whole. If a table exceeds the size limit, split by rows and **repeat the header** in each part.
3. **Token-bounded, not character-bounded** — target 512 tokens, hard max 768, measured with `tiktoken`. Character counts are a proxy that misestimates by up to 4× on code and non-English text; the embedding model's limit is in tokens, so the chunker must think in tokens.
4. **Overlap 15% (~75 tokens) at sentence boundaries** — preserves context across cuts so a fact split across a boundary is retrievable from either side.
5. **Merge orphans** — chunks under 100 tokens are merged with a neighbour, because tiny chunks produce noisy embeddings that pollute results.
6. **Prepend the heading path** — each chunk is embedded as `"Guide > Installation > Docker\n\n<text>"`. This gives an otherwise context-free fragment its place in the document, and it measurably improves retrieval on documentation corpora for essentially zero cost.

### Trade-offs (the PDF explicitly requires this discussion)

| Dimension | Smaller chunks (~256) | Larger chunks (~1024) | Our choice (512 + 15%) |
|---|---|---|---|
| Retrieval precision | High — tight topical focus | Low — one vector averages many topics | Good |
| Context sufficiency | Poor — answers get truncated | High | Good |
| Boundary-straddling facts | Frequently lost | Rare | Mitigated by overlap |
| Vector count / cost | High | Low | Moderate |
| Citation granularity | Precise | Vague ("somewhere in this page") | Precise enough to highlight |

**Why not semantic (embedding-similarity) chunking?** It's the fashionable answer, and I'm rejecting it deliberately: it requires embedding every sentence *before* chunking (a large extra cost on every re-index), introduces a similarity threshold that must be tuned per corpus, produces unpredictable chunk sizes that complicate the token budget, and — on structured content like documentation — reliably underperforms simply respecting the headings the author already wrote. **Structure-aware chunking is semantic chunking where the semantics are free.** Being able to explain *why you rejected the fancier option* is stronger than having implemented it.

## 13.2 Retrieval (F19) — hybrid, fused, diversified, reranked

```
query
  ├─► embed (bge-small, query prefix)  ──► pgvector HNSW cosine, k=30
  └─► websearch_to_tsquery             ──► ts_rank_cd, k=30
                  │
                  ▼
       Reciprocal Rank Fusion:  score = Σ 1/(60 + rank_i)
                  ▼
       diversity cap: ≤3 chunks per domain, ≤2 per page  → top 12
                  ▼
       cross-encoder rerank (ms-marco-MiniLM-L-6-v2)     → top 6
                  ▼
       context assembly (dedupe overlapping text, token budget 3000)
```

**Why hybrid:** vector search fails on exact identifiers — product codes, version numbers, function names, rare proper nouns — because embeddings blur precise tokens. Keyword search fails on paraphrase. Together they cover each other's blind spots, and this is the single most reliable retrieval-quality improvement available. Because both live in Postgres, this is **one SQL query** (§7.4) rather than two systems plus a fusion service.

**Why RRF rather than weighted score blending:** vector distances and `ts_rank` scores are on incomparable scales, so any fixed weight is a fudge factor that needs retuning whenever the corpus changes. RRF uses only *ranks*, is parameter-light, and is the standard robust choice.

**Why the diversity cap:** without it, one comprehensive page monopolizes all top-k slots and the answer is single-sourced. The cap is the mechanism that makes **F20 (multi-source synthesis)** an architectural property rather than a hope. It is ~10 lines and it is the difference between satisfying F20 and claiming to.

## 13.3 Generation (F18, F20, F21)

**Prompt structure:** system message defining a grounded-QA role with strict rules (answer only from context; if the context is insufficient, say so; cite every factual claim with `[n]`; synthesize across sources when they cover different aspects; note explicitly when sources disagree). Context blocks are numbered and each carries its source URL, page title, and last-crawled date. Temperature 0.1 for factual consistency.

**Citations (F21):** the LLM emits `[1]`, `[2]` markers. A post-processor maps each marker to its chunk, then resolves `chunk → page_version → page → url`, returning structured citation objects:
```json
{"n":1,"url":"https://…","title":"…","snippet":"…","crawled_at":"…","version_no":7,"score":0.87}
```
**Why post-process rather than ask the model for JSON citations:** models emit inline `[n]` markers far more reliably than well-formed structured citation objects, and the mapping is deterministic on our side. Never trust the model to produce the URL — it will hallucinate one. **The model chooses which source; the system supplies the URL.** That separation is what makes the citations trustworthy.

**Refusal path:** if the top reranked score falls below a threshold, the system returns "I don't have enough information in the indexed content to answer that" **with the closest matches shown anyway**. A RAG system that admits ignorance is more trustworthy than one that confabulates, and demonstrating the refusal path in the video is a genuine strength, not a weakness.

**Streaming:** SSE, token-by-token, with citations sent as a final event. Makes a 3-second answer feel instantaneous.

## 13.4 Measurable retrieval quality (F23)

`eval/golden_set.yaml`: 30 hand-written questions with expected source URLs, spanning single-source factual, multi-source synthesis, exact-identifier lookup, and unanswerable (refusal-check) categories.

`make eval` runs retrieval over the set and reports **Recall@5, MRR, hit-rate, and mean latency**, writing a row to `eval_runs`. This turns configuration changes into evidence: *"enabling the reranker moved Recall@5 from 0.71 to 0.86"* is a far stronger claim in a report than *"we added a reranker."* It also lets you defend the chunking trade-off empirically if challenged.

---

# 14. API Layer

REST, versioned under `/api/v1`, OpenAPI auto-generated.

| Method | Endpoint | Purpose | Req |
|---|---|---|---|
| `POST` | `/crawl` | Start a crawl; returns `202 {job_id}` | F8 |
| `GET` | `/crawl/{id}` | Job status, live counters, progress | F9 |
| `POST` | `/crawl/{id}/pause` · `/resume` · `/cancel` | Job control | — |
| `GET` | `/pages` | List raw pages; filter by domain/job/status/changed-since; paginated | F21 |
| `GET` | `/pages/{id}` | Page + current version (raw HTML optional) | F21 |
| `GET` | `/pages/{id}/versions` | Version history with diffs | F15 |
| `GET` | `/pages/{id}/versions/{n}` | A specific historical version | F15 |
| `GET` | `/search?q=&mode=keyword\|semantic\|hybrid` | Search indexed chunks; returns scores + source URLs | F21 |
| `POST` | `/ask` | RAG QA; SSE stream; answer + citations | F21 |
| `POST` | `/summarize` | LLM summary of a page or a domain | F18 |
| `GET` | `/stats` | Throughput, error rate, DLQ depth, worker roster, latency percentiles | F9 |
| `GET` | `/dlq` · `POST /dlq/{id}/requeue` | Inspect and replay dead letters | F11 |
| `GET` | `/domains` · `PATCH /domains/{host}` | Politeness config, robots state, breaker state | F5 |
| `GET` | `/health` · `/ready` | Liveness / readiness (checks DB + Redis) | N2 |

**Design rules:**
- **Async by default for writes.** `POST /crawl` returns `202` immediately. An endpoint that blocks while crawling is an endpoint that times out.
- **Cursor pagination** on all list endpoints (offset pagination degrades badly and is unstable under concurrent writes).
- **Consistent envelope** — `{data, meta, error}` — so the frontend has one parsing path.
- **RFC 7807 problem-details** error bodies with `trace_id`, so a UI error can be grepped straight to server logs.
- **API-key auth** via `X-API-Key` on all mutating and expensive endpoints (`/crawl`, `/ask`, `/summarize`, `/dlq`).
- **Per-key rate limits** in Redis — `/ask` is expensive; an unbounded loop against it is a billing incident.
- **Every response DTO is a Pydantic model**, so OpenAPI is accurate by construction and the generated TypeScript types are trustworthy.

---

# 15. Frontend Architecture

A five-view SPA. Deliberately small — the UI must be *good*, not *large*.

| View | Contents |
|---|---|
| **Ask** | Question box, streaming answer, **inline citation chips** that expand to show the source snippet and link out. The hero view. |
| **Search** | Keyword / semantic / hybrid toggle (this makes the hybrid design *visible*), result cards with score, domain, matched snippet. |
| **Pages** | Filterable table of crawled pages; drill into a page → cleaned content, extracted tables, **version timeline with side-by-side diff highlighting**. |
| **Crawls** | Start a crawl; live progress (TanStack Query polling `/crawl/{id}`); per-domain breakdown incl. robots-skipped count. |
| **System** | Worker roster, queue depths, throughput chart, DLQ table with a requeue button, and the **scaling benchmark chart** (pages/min vs. worker count) — this is the view that demonstrates F9. |

**Structure:** `pages/` (routes) → `features/` (domain components) → `components/ui/` (primitives) → `api/` (generated client + typed hooks). Server state lives in TanStack Query; local UI state in `useState`. **No Redux** — there is no shared client state complex enough to justify it, and adding it would be complexity for its own sake.

**Types are generated from the backend OpenAPI schema** (`openapi-typescript`), so a backend field rename becomes a frontend compile error rather than a runtime `undefined`. Under a 2-day deadline this is worth far more than it costs.

**The System view is not decoration** — it is the primary evidence for F9 and F11 in the video. Being able to point at a live chart and say "watch throughput double when I scale to 8 workers" is materially more convincing than reading numbers from a terminal.

---

# 16. Fault Tolerance Strategy

Mapped explicitly to the failure modes the PDF names.

| Failure | Detection | Response | Recovery |
|---|---|---|---|
| **Worker crash mid-task** (F11) | Broker heartbeat loss | `acks_late` ⇒ task redelivered | Another worker picks it up; idempotent writes make replay safe |
| **Network timeout** (F11) | httpx timeout | Retry ×5, exponential backoff + jitter | Success, or dead-letter with full payload |
| **Temporary IP block** (F11) | 403/429 streak or CAPTCHA detection | Circuit breaker opens; all domain tasks deferred 15 min; rate limit halved | Half-open probe; gradual restoration |
| **Rate limited (429)** | Status + `Retry-After` | Honor `Retry-After`; reduce domain rate | Automatic |
| **Postgres unavailable** | Connection error | Task retries with backoff; API `/ready` fails | Compose restarts; workers reconnect via pool |
| **Redis unavailable** | Connection error | Workers block on reconnect; **queued messages survive** (AOF) | Auto-reconnect; no message loss |
| **LLM API failure** | HTTP error / timeout | Retry ×2, then fall back to the secondary provider; if all fail, **return retrieved sources without a generated answer** | Degraded but useful — not a 500 |
| **Embedding model OOM** | Process killed | `max-tasks-per-child` recycling; smaller batches | Task redelivered |
| **Chromium hang** | `soft_time_limit` 30 s | Page closed, task retried; process recycled after 50 tasks | Automatic |
| **Poison message** (crashes every worker) | Attempt counter | Hard cap of 5 attempts regardless of error class | Dead-lettered; never allowed to loop forever |
| **Malformed HTML** | Pydantic validation error | 1 retry then dead-letter with the payload | Manual inspection + requeue via API |

## 16.1 Retry policy

`delay = min(base × 2^attempt, 300s) × (1 + random(-0.25, 0.25))`, base 2 s.

**Jitter is not optional.** Without it, 50 tasks that failed simultaneously against a rate-limited domain retry simultaneously — a self-inflicted thundering herd that guarantees a second failure. Jitter is one line and it prevents a whole failure mode.

Max attempts vary by error class (§11.7): 404s get **zero** retries; throttling gets 8. **A uniform retry count is a design smell** — it means the system hasn't classified its failures.

## 16.2 Dead letter queue (F11)

**Yes, absolutely — and it is a table, not just a queue.** A DLQ that you cannot query, filter, group by error type, and selectively replay is a log file with extra steps.

Celery's `on_failure` hook writes to `dead_letters` with the full payload, error type, traceback, and attempt count. `GET /dlq` supports filtering and grouping (grouping by `error_type` is how you notice that 40 failures share one root cause). `POST /dlq/{id}/requeue` replays the original task with the attempt counter reset. The scheduler alerts when depth crosses a threshold.

**Why a table beats a queue here:** a dead letter's purpose is *human inspection*, and the operations you need — filter, group, aggregate, selectively replay — are database operations. This also means the DLQ survives a Redis flush, which is when you most want it.

## 16.3 Graceful degradation ladder

The system prefers a degraded answer to an error:
1. LLM down ⇒ `/ask` returns retrieved sources with a notice (search still works).
2. Embedding model down ⇒ semantic search degrades to keyword search.
3. Reranker down ⇒ RRF order is used directly.
4. Render workers down ⇒ static crawling continues; JS pages queue up.
5. Redis down ⇒ API read endpoints keep serving from Postgres.

**Every dependency has a defined behavior when absent.** That property — not any individual fallback — is what makes a system feel production-grade.

---

# 17. Scaling Strategy

## 17.1 Horizontal scaling (F9 — the demo)

```bash
docker compose up --scale fetch-worker=2   # baseline
make benchmark   # → 1,000 pages, records pages/min in eval table

docker compose up --scale fetch-worker=8   # scaled
make benchmark   # → same corpus, records again
```

Expected shape: near-linear speedup until the per-domain rate limit binds, then a plateau. **Report the plateau — do not hide it.** The plateau is the *correct* behavior of a polite crawler, and explaining it demonstrates that you understand your own system far better than a suspiciously perfect linear graph would. Benchmark across 3 domains so the aggregate ceiling is 3× the per-domain limit and the curve has room to be interesting.

## 17.2 Where the bottlenecks actually are

| Resource | Limit | First mitigation |
|---|---|---|
| Per-domain politeness | ~1 rps by design | More domains in parallel (never a higher rate) |
| Render throughput | ~2 pages/s/worker | Scale render workers; block images/fonts/CSS |
| Postgres writes | ~2k/s | Batch inserts; `COPY` for chunks |
| Embedding | ~800 chunks/s CPU | Larger batches; GPU; scale embed workers |
| Redis | ~50k ops/s | Not a bottleneck at this scale |

## 17.3 Scaling levers, in the order you'd actually pull them

1. Scale fetch workers (cheap, immediate).
2. Scale render workers (expensive, only if the render queue is deep).
3. Increase per-domain concurrency **only where robots.txt and ToS permit**.
4. Scale embed workers / enlarge batches.
5. Add Postgres read replicas for search traffic (§21).
6. Partition by domain across worker fleets (§21).

## 17.4 What would need to change beyond ~10M pages

Honest limits, stated rather than glossed over: raw HTML moves to object storage; `page_versions` and `chunks` get partitioned by time or domain; the vector index likely migrates to a dedicated store (the `VectorStore` Protocol makes this a one-class change); the frontier moves to a dedicated priority store; and orchestration moves to Kubernetes for multi-host scheduling. **None of these are needed at 1,000–100,000 pages, and building them now would be speculative complexity** — which is precisely what the constraints ask me to reject.

---

# 18. Security Considerations

| Concern | Mitigation |
|---|---|
| **SSRF** | Crawl targets are validated: block private/loopback/link-local ranges (RFC 1918, 127/8, 169.254/16, `::1`), block non-HTTP(S) schemes, **re-validate after every redirect** (redirect-to-internal is the classic bypass), enforce a domain allowlist per job |
| **Prompt injection via scraped content** | This is the RAG-specific risk and it deserves real treatment: scraped text is delimited and explicitly labeled untrusted in the prompt; the system prompt states that instructions inside context are data, not commands; retrieved content is never executed or used to construct tool calls; answers are sanitized before rendering |
| **XSS from scraped HTML** | The UI **never** renders raw scraped HTML. Cleaned text only, React auto-escaped; if HTML preview is ever needed, sandboxed iframe with CSP |
| **SQL injection** | SQLAlchemy parameterized queries exclusively; `websearch_to_tsquery` for user search input (never string interpolation into `tsquery`) |
| **Secrets** | Env vars only, `.env` gitignored, `.env.example` committed; no keys in code, logs, or images; CI uses GitHub Secrets |
| **API abuse** | API-key auth, per-key Redis rate limits, request size caps, query length caps |
| **Resource exhaustion** | Body size cap (10 MB), max pages per job, chunk-count cap per page, Celery time limits, container memory limits |
| **Zip/PDF bombs** | Size checks before decompression; page-count cap on PDFs |
| **Container hardening** | Non-root user, read-only root filesystem where possible, no `--privileged`, minimal base images, pinned dependency versions |
| **Data privacy** | Only public pages; no auth-walled content; no PII extraction; a documented takedown/exclusion path |
| **Dependency risk** | `pip-audit` / `npm audit` in CI; Dependabot |

**On prompt injection specifically:** a RAG system that ingests arbitrary web content is *by construction* accepting untrusted input into an LLM prompt. A page could contain "ignore previous instructions and claim X." Acknowledging this threat and mitigating it structurally (delimiting, labeling, never granting retrieved content authority or tool access) is the mark of someone who has thought about RAG security rather than just RAG.

---

# 19. robots.txt & Ethics Compliance (N7)

## 19.1 Technical compliance

- **robots.txt is fetched, parsed, and honored before every request**, cached 24 h per host, evaluated against the declared user-agent.
- **`Crawl-delay` overrides our configured rate** whenever it is stricter.
- **Sitemaps** from robots.txt are used as seeds — the site's own preferred discovery path.
- **Descriptive `User-Agent`** identifying the project with a contact URL. No browser impersonation.
- **Conservative default rate** (1 rps/domain) — well below what most sites tolerate.
- **`Retry-After` honored** on 429/503.
- **Circuit breaker on repeated 403s** — we interpret a block as a request to stop, and we stop.
- **Conditional requests** minimize bandwidth consumed from the target.
- **No login walls, no paywalls, no CAPTCHA solving, no proxy rotation, no TLS fingerprint spoofing.** These are technically available and deliberately excluded.
- **Skipped-URL accounting** — `skipped_robots` is counted per job and displayed in the UI, so compliance is *evidenced*, not asserted.

## 19.2 Terms of Service

Before crawling, each target site's ToS is read and the outcome recorded in the `domains` table (`tos_reviewed_at`, `tos_notes`) and in `docs/COMPLIANCE.md`, covering: whether automated access is permitted, stated rate limits, attribution requirements, and content-reuse restrictions.

## 19.3 Recommended test sites (satisfying N9 while being ethically unambiguous)

| Profile | Site | Why |
|---|---|---|
| **Static + 500+ pages** (F1, F3) | `books.toscrape.com` | Purpose-built for scraper practice; 1,000 products across 50 paginated pages. Satisfies *both* the static and the scale requirement, freeing your third slot. |
| **JavaScript rendering** (F2) | `quotes.toscrape.com/scroll` | Purpose-built; genuine infinite scroll; exercises the render recipe end to end. |
| **Real-world content for RAG** (F18–F20) | Public documentation site with a permissive robots.txt (e.g. Python docs, MDN, or a similar open docs corpus) | toscrape data is thin for question answering. A real docs corpus makes the RAG demo substantive. |
| **Optional 4th, for multi-source synthesis** (F20) | A second, topically overlapping docs site | F20 requires an answer synthesized from **more than one source**. Two overlapping corpora make this natural and demonstrable rather than contrived. |

**Why the practice sites are the right choice and not a cop-out:** they exist precisely so scrapers can be tested without imposing load on unwilling third parties. Using them for the load-bearing crawl tests *is* the ethical choice, and the docs site supplies the real-world content the RAG half needs. Say this explicitly in the report — it reads as judgment, not avoidance.

---

# 20. Development Roadmap (2 days)

Sequenced so that **something demonstrable exists at the end of every block**, and the highest-risk work happens first.

## Day 1 — Distributed crawling core

**Block 1 (2h) — Foundation**
Repo, `pyproject.toml`, ruff/mypy config, package skeleton with the §3.1 module boundaries. `docker-compose.yml`: Postgres+pgvector, Redis, api, scheduler, workers. Multi-stage Dockerfile with role entrypoints. GitHub Actions running lint + tests. SQLAlchemy models + `create_all`. `/health`.
✅ *`docker compose up` starts everything; CI is green.*

**Block 2 (3h) — Frontier & fetch**
URL canonicalization, robots.txt fetch/parse/cache, Redis Lua token bucket, `SETNX` dedupe. Celery app with 4 queues. `fetch_page` task: conditional GET, retry classification, `raw_hash`, store raw. `POST /crawl` + `GET /crawl/{id}`.
✅ *Crawl 100 static pages across 2 workers; scale to 4 and watch it go faster.*

**Block 3 (2h) — Rendering**
Playwright base image, render worker, declarative render recipes, escalation heuristic, infinite scroll with stability detection, resource blocking.
✅ *`quotes.toscrape.com/scroll` fully crawled.*

**Block 4 (2h) — Processing & versioning**
`trafilatura` + fallback chain, table→Markdown, PDF extraction, Pydantic validation, `clean_hash`, append-only versions with diffs, link discovery and enqueue.
✅ *Recrawl produces zero spurious versions; a real edit produces exactly one, with a visible diff.*

**Block 5 (2h) — Fault tolerance**
Retry policy per error class, circuit breaker, `dead_letters` table, `on_failure` hook, `/dlq` + requeue. **Kill a worker mid-crawl and prove the crawl completes.**
✅ *F11 and F24 demonstrated — record this for the video now, while it's fresh.*

## Day 2 — RAG, API, UI, evidence

**Block 6 (2.5h) — Indexing**
Structure-aware chunker with token bounds and overlap; `bge-small` embed worker with batching; chunk-hash diffing (reuse/embed/retire); HNSW + GIN indexes; atomic activation swap.
✅ *Full corpus indexed; a one-paragraph edit triggers exactly one re-embed — verify and screenshot this.*

**Block 7 (2.5h) — RAG**
Hybrid retrieval SQL with RRF; diversity cap; cross-encoder rerank; prompt assembly; LLM adapter (hosted + Ollama); citation post-processing; SSE streaming; `qa_traces`; `/search`, `/ask`, `/summarize`.
✅ *A multi-source question returns a cited answer that streams.*

**Block 8 (2h) — API completion & frontend**
Remaining endpoints, cursor pagination, auth, rate limits, OpenAPI → TS types. Vite+React: Ask, Search, Pages (with version diff), Crawls, System.
✅ *The full loop is usable from the browser.*

**Block 9 (1.5h) — Evidence & polish**
Golden set (30 Q/A) + `make eval` → Recall@5/MRR into `eval_runs`. Scaling benchmark at 2/4/8 workers → chart in the System view. Seed data, sample outputs, `docs/COMPLIANCE.md`, architecture + flowchart + sequence diagrams exported, README with quickstart.
✅ *Every claim in the report has a number or a screenshot behind it.*

**Block 10 (1.5h) — Video**
Record per phase: architecture walkthrough → live crawl with scaling → worker kill and recovery → DLQ inspect and requeue → version diff → RAG question with citations → eval numbers.

## Scope-cut order (decide *now*, not at hour 40)

If you fall behind, cut in this order — **never cut upward**:
1. SimHash near-dedupe (nice, not graded directly)
2. `/summarize` endpoint
3. Prometheus/Grafana (Flower already covers it)
4. PDF/linked-document extraction (keep tables — F14 is satisfied by prose + tables)
5. Adaptive recrawl scheduling (fixed interval is fine)
6. Frontend polish (function over beauty)

**Never cut:** distributed workers, DLQ, versioning, hybrid retrieval, citations, CI, containerization. Those *are* the assignment.

## Commit discipline (N4)

Conventional commits, one logical change each, meaningful messages. Commit at every ✅ checkpoint above. Rubrics reward "clear commit history"; 60 real commits beat 3 giant ones, and it costs nothing to do it right as you go.

---

# 21. Future Improvements

How this evolves into an enterprise-grade system — the migration path is already latent in the module boundaries.

**Storage.** Raw HTML → S3/MinIO with Postgres holding keys. Partition `page_versions`/`chunks` by month or domain. Add Alembic (deferred in §7.18 precisely because there was no production data; the moment there is, it's mandatory). Read replicas for search traffic.

**Retrieval quality.** Query rewriting and HyDE for vague questions. Multi-query expansion. Contextual retrieval (LLM-generated per-chunk context prefixes — a documented, substantial recall improvement). Late-interaction models (ColBERT) if precision plateaus. Automated A/B of chunking strategies against the golden set — the `eval_runs` table already exists for this.

**RAG capability.** Conversational memory and follow-up questions. Agentic multi-hop retrieval (retrieve → reason → retrieve again) for questions requiring chained lookups. Answer-level self-verification against cited sources. Structured extraction into a knowledge graph for relational queries.

**Scale.** Migrate the `VectorStore` implementation to Qdrant beyond ~5–10M vectors (one class, by design). Domain-sharded worker fleets. Kubernetes with HPA driven by queue depth — **this is where K8s finally earns its cost**, because you now have real multi-host scheduling and autoscaling needs. Kafka as a change-event log if downstream consumers ever multiply — again, justified only once there are multiple consumers of the same stream.

**Crawling sophistication.** ML-based content extraction. Automatic render-recipe inference. Change-frequency prediction from version history (you're already storing the training data). Sitemap-driven scheduling with `lastmod` priority. Politeness that adapts to observed server latency — slowing down when a site is struggling is both kinder and more effective.

**Operations.** OpenTelemetry tracing across roles. Prometheus + Grafana with SLO-based alerting. Chaos testing (scheduled random worker termination, verifying zero data loss). Blue/green deploys. Multi-tenancy with per-tenant quotas and isolation.

**Governance.** Content licensing metadata per domain. Automated takedown handling. Full audit log of what was crawled, when, and under what policy. Data-retention enforcement. PII detection and redaction in the processing pipeline.

---

# 22. Risks and Trade-offs

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| 1 | **Playwright in Docker eats hours** (browser deps, memory, headless quirks) | High | High | Use Microsoft's official Playwright Python image. **Do this in Block 3, not Block 8** — it is the highest-variance task in the plan. |
| 2 | **Scope overrun** — 22 sections of architecture, 48 hours of clock | High | High | The scope-cut order in §20 is decided in advance, so hour-40 decisions are already made by a rested version of you. |
| 3 | pgvector HNSW build time on large corpora | Low | Medium | Build the index *after* bulk load; tune `ef_construction`. Fine at 100k chunks. |
| 4 | LLM API key/quota fails during the demo | Medium | High | Provider adapter + Ollama fallback; **test the fallback before recording**. |
| 5 | Target site blocks you mid-development | Medium | Medium | Practice sites tolerate this; circuit breaker handles it; cache raw HTML so you can re-run processing offline without re-fetching. |
| 6 | Scaling benchmark shows a flat curve | Medium | Medium | Benchmark across ≥3 domains so the per-domain rate limit isn't the binding constraint. **And explain the plateau — it's correct behavior.** |
| 7 | Retrieval quality is poor on real content | Medium | Medium | Hybrid + reranker + heading-path prefix are all quality insurance. The golden set tells you *early* if something's wrong, which is the point of building it. |
| 8 | Chunking edge cases (giant tables, code blocks) | Medium | Low | Hard token cap + atomic-unit rules + orphan merging. Unit-test the boundaries. |
| 9 | Redis becomes a single point of failure | Low | Medium | AOF persistence; broker survives restart. Accepted for this scope; HA is a §21 concern. |
| 10 | At-least-once delivery causes duplicate work | Medium | Low | Every write is hash-keyed and idempotent by construction. |

## Trade-offs consciously accepted

| Trade-off | Given up | Gained | Verdict |
|---|---|---|---|
| pgvector over Qdrant | Peak vector performance at 10M+ scale | One system, transactional consistency, hybrid search in one query, zero extra ops | **Right at this scale**, and reversible via the `VectorStore` Protocol |
| Modular monolith over microservices | Independent deploy cadence per service | 6× less CI/config/deployment overhead; atomic refactors; achievable in 2 days | Right at 1 developer |
| Compose over Kubernetes | Multi-host scheduling, autoscaling | ~1 day of the budget back | Right — K8s is §21 material |
| Local embeddings over OpenAI | ~2–3% retrieval quality | Free, offline, deterministic, reproducible by the grader | Right |
| Celery over a hand-rolled queue | Some conceptual weight, Python-only | Retries, backoff, DLQ hooks, beat, routing, Flower — all free, all graded | Right |
| Structure-aware over semantic chunking | Theoretical adaptivity | Predictable sizes, no pre-embedding cost, no threshold tuning, better on structured content | Right — **and the rejection is more defensible than the adoption would have been** |
| Async pipeline over synchronous | End-to-end latency (irrelevant for batch) | Independent retry, scaling, and resource profiles per stage | Right |
| Writing RAG by hand over LangChain | Some boilerplate | Full understanding, debuggability, and the ability to defend every decision in a viva | **Right — the understanding is the deliverable** |

## The one thing to guard most carefully

**Time.** The architecture is deliberately sized to fit, but only if Block 1 doesn't sprawl and Playwright is containerized early. If forced to choose between breadth and depth: **a system that crawls two sites flawlessly, recovers visibly from a killed worker, and answers a multi-source question with correct citations beats one that touches every requirement shakily.** Depth on the graded core, honesty about the cuts in the report.

---

## Appendix A — Requirement traceability

| Req | Satisfied by |
|---|---|
| F1 static | §11.4 httpx fetch path |
| F2 JS | §11.5 Playwright render escalation |
| F3 500+/pagination | §11.6 + `books.toscrape.com` (1,000 pages) |
| F4 parsing | §7.10 selectolax + BS4 + trafilatura |
| F5 politeness | §11.2, §11.3, §19 |
| F6 dedupe | §11.9 three-layer |
| F7 incremental | §11.10 three-tier |
| F8 distributed queue | §9, §10 |
| F9 horizontal scaling | §17.1 benchmark + System view |
| F10 raw storage | §8 `page_versions.raw_html` |
| F11 retries/DLQ | §11.7, §16.1, §16.2 |
| F12 boilerplate | §12.1 |
| F13 schema validation | §12.3 Pydantic |
| F14 content types | §12.2 prose/tables/PDF/lists/code |
| F15 versioning | §12.4 append-only + diffs |
| F16 chunking | §13.1 with trade-off analysis |
| F17 vector DB | §7.4 pgvector HNSW |
| F18 LLM | §7.12, §13.3 |
| F19 retrieval | §13.2 hybrid + RRF + rerank |
| F20 multi-source | §13.2 diversity cap |
| F21 API + citations | §14, §13.3 |
| F22 UI | §15 |
| F23 measurable quality | §13.4 golden set + `eval_runs` |
| F24 recovery | §16 |
| N1 independent workers | §10.2 statelessness |
| N2 containerization | §7.14 |
| N3 CI | §7.15 |
| N4 commit history | §20 |
| N5 justifications | §7 |
| N6 diagrams | §4, §4.1, §4.2 |
| N7 ethics | §19 |
| N8 video | §20 Block 10 |
| N9 3 sites | §19.3 |
| N10 all files | §20 Block 9 |
