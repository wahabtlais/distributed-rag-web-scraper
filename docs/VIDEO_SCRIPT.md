# Video Walkthrough Script

Structured as separable segments — record it as one continuous video, or
split it (e.g. Part 1: Overview + Phases + Demo, Part 2: Code & Folder Tour).
Each segment below is marked with an estimated length and works as a
stand-alone recording if you split.

Everything marked **[VERIFIED]** was actually executed against the running
stack while writing this script — real numbers, not estimates.

---

## 0. Pre-flight (before you hit record — 5 min)

```bash
# 1. Stack up (all 10 containers)
docker compose -f docker-compose.yml -f docker-compose.test.yml --profile test ps

# 2. Backend alive
curl http://127.0.0.1:8000/health      # {"status":"ok"}
curl http://127.0.0.1:8000/ready       # {"database":true,"redis":true}

# 3. There is indexed content — the single most important check
docker compose exec -T postgres psql -U ragcrawl -d ragcrawl \
  -c "SELECT count(*) FROM chunks WHERE is_active;"

# 4. Warm the embedding + reranker models once, so your first on-camera
#    question doesn't stall 30-60s waiting on a cold download
docker compose exec -T api python -c "
from sentence_transformers import SentenceTransformer, CrossEncoder
SentenceTransformer('BAAI/bge-small-en-v1.5')
CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')
print('models warm')"
```

If a crawl's content isn't showing up in Search/Ask yet, it's probably queued
behind an older crawl's backlog (real, benign — see Phase 9 below). Force it
directly instead of waiting:

```bash
docker compose exec -T api python -m ragcrawl.cli reindex --domain quotes.toscrape.com --force
```

**[VERIFIED]** — embedded 49 chunks in seconds; Search (`Albert Einstein
quote`) and Ask (`What did Albert Einstein say about the world?`, cited to
`quotes.toscrape.com/tag/life/page/1`) both worked immediately after.

Start the frontend: `cd frontend && npm run dev` → http://localhost:5173
API key: `changeme-local-dev-key`

---

## SEGMENT A — Opening + Phase Overview (~4 min)

### Opening (30 sec)

> "Hey — I want to walk you through what I built: a distributed,
> fault-tolerant web crawler with a retrieval-augmented generation layer on
> top. It crawls sites, tracks real content changes over time, indexes
> everything for hybrid search, and answers questions with citations back to
> the exact source and version. One codebase, one Docker image, six roles
> picked at startup, coordinating only through Redis and Postgres.
>
> I built this in eleven phases. I'll go through them quickly, then show you
> the code, then the folder structure, then a live demo."

### Phases — one to two lines each

> **Phase 1 — Foundation.** Tooling, CI, and two risk spikes before writing
> any real logic: proving headless Chromium runs in Docker, and proving at
> least one LLM provider works with zero API keys.

> **Phase 2 — Crawling core.** Every URL passes through one admission
> pipeline — canonicalize, dedupe, robots.txt, circuit breaker, then a
> Redis Lua token-bucket rate limiter, so scaling workers never increases
> request rate against any single site.

> **Phase 3 — Content extraction.** Three tools for three jobs — fast
> selector parsing, table extraction, and boilerplate removal — to turn raw
> HTML into clean text, tables, and PDFs.

> **Phase 4 — Versioning.** An append-only version history, so we only
> create a new version when content actually changed, and every citation
> can point at an exact version, not just a URL.

> **Phase 5 — Chunking and indexing.** Structure-aware, token-bounded
> chunking — splits on headings and paragraphs, never mid-table or
> mid-code-block.

> **Phase 6 — The RAG engine.** Hybrid retrieval (vector plus keyword,
> fused with Reciprocal Rank Fusion), a cross-encoder reranker, diversity
> filtering, and a provider-agnostic LLM adapter with citation generation.

> **Phase 7 — API.** Nineteen FastAPI endpoints, fully typed, with the ask
> endpoint streaming its answer token-by-token over Server-Sent Events.

> **Phase 8 — Frontend.** A React dashboard so none of this needs raw JSON
> to use.

> **Phase 9 — Real-world hardening.** Offline chaos and end-to-end tests
> against a generated test site — this is where I found the project's
> nastiest real bugs, which I'll get into during the demo.

> **Phase 10 — Evaluation.** A thirty-question golden set and ablation
> studies — the measured result: hybrid retrieval scores 0.90 Recall@5,
> keyword-only collapses to 0.20.

> **Phase 11 — Docs, demo, and deployment bugs.** A one-command demo path
> that surfaced two more real bugs only a genuine fresh deployment could
> ever find.

---

## SEGMENT B — Code File Tour (~4–5 min)

For each file: open it, scroll to the part named, say the script line in your
own words.

### 1. `docs/ARCHITECTURE.md` (§7) — ~20 sec

Scroll to the technology table in §7.

> "Every technology choice I made is documented here with the alternative I
> rejected and why — Kafka, Kubernetes, Elasticsearch, and a separate vector
> database were all explicitly considered and rejected, with reasons, not
> just picked because they're popular."

### 2. `ragcrawl/frontier/admission.py` — ~40 sec

Scroll to the `admit()` function.

> "This is the one function every single URL in the system passes through
> before anything is ever fetched. Read it top to bottom: canonicalize the
> URL, check if we've seen it before, check robots.txt, check the circuit
> breaker, check the rate limiter. Any one of those returning false stops
> the URL right here — nothing downstream gets a chance to fetch it anyway.
> This is the actual ethics enforcement, not a policy document — it's code
> that runs on every request."

### 3. `ragcrawl/frontier/politeness.py` — ~30 sec

Scroll to the Lua script / `try_acquire` function.

> "This is the rate limiter, and it's implemented as a Lua script that runs
> atomically inside Redis. The reason it has to be Lua and not plain Python
> is that a naive 'read the count, then write the count back' has a race
> condition the instant you have more than one worker — two workers can
> both see 'we're under the limit' at the same moment and both proceed,
> silently doubling the real request rate. This script is atomic, so no
> matter how many worker replicas I scale to, they all share one
> enforcement point."

### 4. `ragcrawl/indexing/chunker.py` — ~30 sec

Scroll to `chunk_prose()`.

> "This is where page content gets cut into chunks for embedding. It splits
> on paragraph and heading boundaries, not a fixed character count, and the
> token counts here come from `tiktoken` — actual token counts, because
> that's what determines whether a chunk fits an embedding model's window.
> Tables and code blocks, elsewhere in this file, are never split at all —
> they're treated as atomic units regardless of length."

### 5. `ragcrawl/rag/retrieval.py` — ~30 sec

Scroll to the hybrid query / RRF fusion.

> "This is hybrid retrieval — a vector similarity search and a keyword
> full-text search running as one query against Postgres, fused with
> Reciprocal Rank Fusion. This is the code behind the 0.90-versus-0.20
> result I'll show you numbers for later — keyword search alone is
> measurably much worse on this corpus."

### 6. `ragcrawl/tasks/fetch.py` — ~30 sec

Scroll to `fetch_page()` and `_handle_error()`.

> "This is the actual fetch task. Notice it re-checks the circuit breaker
> and rate limiter on every single attempt — not just once at admission —
> because those two things change moment to moment. And notice it does
> _not_ re-run the duplicate check on retry, deliberately: doing that would
> mark every retry attempt as a duplicate of itself and silently kill the
> whole crawl."

### 7. `docker-compose.yml` — ~20 sec

Scroll to the service definitions.

> "One image, six roles, selected by an environment variable at container
> startup. None of the worker services have a fixed container name — that's
> specifically so `docker compose up --scale fetch-worker=8` works; Compose
> refuses to scale a service that has one."

### 8. `docs/DECISIONS.md` — ~20 sec

Scroll through a few entries.

> "And this is the honest log — every non-obvious decision and every real
> bug I found while building this, dated, with what I tried, what actually
> went wrong, and why I fixed it the way I did."

---

## SEGMENT C — Folder Structure Tour (~3–4 min)

Open the project root in your editor's file tree and expand as you go.

> "Quick tour of how this is organized, because the structure itself
> reflects the architecture."

- **`ragcrawl/`** — "The whole backend, one Python package. Everything below
  this is a submodule with one job."
  - **`ragcrawl/core/`** — "Shared foundations everything else depends on:
    config, database setup, ORM models, enums, exceptions. Nothing in here
    imports from any of the folders below — it's the bottom of the
    dependency chain on purpose."
  - **`ragcrawl/frontier/`** — "URL admission: canonicalization, dedupe,
    robots.txt, the circuit breaker, the rate limiter. The gatekeeper folder
    — this is the admission pipeline I just showed you."
  - **`ragcrawl/fetcher/`** — "Actually getting a page: the HTTP client,
    failure classification, and the Playwright render escalation logic for
    JavaScript-heavy pages."
  - **`ragcrawl/extract/`** — "Turning raw HTML into clean content —
    boilerplate removal, tables, PDFs, metadata, link discovery."
  - **`ragcrawl/versioning/`** — "The append-only version history and
    change detection I mentioned in phase four."
  - **`ragcrawl/indexing/`** — "Chunking, embedding, and the pgvector store
    — turning clean content into searchable vectors."
  - **`ragcrawl/rag/`** — "The retrieval and answer-generation engine:
    hybrid retrieval, reranking, diversity, citations, and the LLM provider
    adapters live in `rag/llm/`."
  - **`ragcrawl/tasks/`** — "Every Celery task — this is what actually runs
    inside each of the six worker roles. `fetch.py`, `render.py`,
    `process.py`, `index.py`, one file per pipeline stage."
  - **`ragcrawl/api/`** — "The FastAPI app. `routers/` has one file per
    endpoint group, `schemas/` has the Pydantic request and response
    models."
  - **`ragcrawl/cli/`** — "Operator commands you run by hand — bootstrap the
    schema, reindex content, run the evaluation harness, seed the demo."

- **`frontend/src/`** — "The React dashboard."
  - **`api/`** — "The typed fetch client and TanStack Query hooks — one hook
    per endpoint."
  - **`pages/`** — "One file per screen — Dashboard, Crawls, Crawl detail,
    Search, Ask."
  - **`components/`** — "Shared UI pieces reused across every screen, so
    there's one place that defines what a status badge or a progress bar
    looks like."
  - **`lib/`** — "Small framework-free helpers — date formatting, and the
    local crawl registry that works around the one missing backend
    endpoint I mentioned earlier."

- **`tests/`** — "Split by what each test actually needs to be true.
  `unit/` needs nothing running. `integration/` needs a real Postgres and
  Redis. `e2e/` needs the whole stack plus the generated fixture site.
  `chaos/` needs the whole stack and deliberately breaks it — kills
  containers, feeds poison messages."

- **`config/`** — "The one place site-specific behavior lives as data, not
  code — render recipes, and the demo's seed URLs."

- **`eval/`** — "The thirty-question golden evaluation set from phase ten."

- **`docs/`** — "Architecture, the decision log, the compliance write-up,
  diagrams, and the report — the paper trail for everything I just told
  you."

- **`docker-compose.yml`, `Dockerfile`, `Dockerfile.playwright`** — "The
  deployment definition — one image built two ways, one for the render
  worker with Chromium, one for everything else."

---

## SEGMENT D — Live Demo (~6 min) **[VERIFIED]**

> "Let me actually show you this running."

### Dashboard

Open http://localhost:5173.

> "Live data — worker roster, queue depths, throughput, straight from the
> running cluster."

### Start a real crawl — Crawls page

Use `https://quotes.toscrape.com/` — a sandbox site published specifically
for scraping practice.

- **Name:** `Quotes demo` · **Seed URL:** `https://quotes.toscrape.com/` ·
  **Max depth:** `1` · **Max pages:** `12`

**[VERIFIED]** discovered hits 47 within ~3 seconds; fetched reaches 10 pages
in about 45 seconds — one request per second per domain, on purpose.

> "Discovered jumped to 47 immediately from link discovery. Fetched is
> climbing slowly on purpose — that's the rate limiter from phase two,
> actually enforcing itself right now. And discovered stopped at 47 while
> max pages is 12 — that cap is enforced at discovery time, which is the
> direct fix for the runaway-crawl bug I found in phase nine."

Click **Details →**, narrate metadata, domain policy, pages list.

### Search

Query `module` → 12 results from `docs.python.org`. Click Hybrid / Semantic /
Keyword and let the ranking visibly change.

> "This is the 0.90-versus-0.20 result from phase ten, made visible."

If the quotes crawl has reindexed, also try `Albert Einstein quote`
**[VERIFIED]**.

### Ask

1. `What does the pass statement do in Python?` — streams a real cited
   answer to `docs.python.org/3/tutorial/controlflow.html`. Click the
   citation chip.
2. `What did Albert Einstein say about the world?` — **[VERIFIED]** cites
   `quotes.toscrape.com/tag/life/page/1`, from the crawl you just ran.
3. `What is the capital city of Brazil?` — **[VERIFIED]** `refused: true`,
   no citations.
   > "It clearly knows this — but it's not in the indexed corpus, so it
   > refuses instead of guessing. That's the property that matters most in any
   > RAG system you'd actually trust."

---

## SEGMENT E — Closing (~45 sec)

> "So — end to end: a crawler that respects the sites it visits by
> construction, a version history so we index real change instead of noise,
> hybrid retrieval with a measured 4.5x recall advantage, and a RAG layer
> that cites everything and refuses when it doesn't know.
>
> 430 tests passing, 85% coverage, CI enforcing coverage gates per package.
> Two things still incomplete, and I'd rather say so than edit around it:
> the full multi-worker scaling benchmark isn't fully run, and there's a
> known race condition on a completely cold model download that's worked
> around but not root-fixed yet.
>
> The biggest thing I'd want you to take from this: almost every real bug in
> this project only showed up once I stopped trusting that passing tests
> meant a working system, and actually ran the thing for real."

---

## Quick reference card

| Item                   | Value                                                                               |
| ---------------------- | ----------------------------------------------------------------------------------- |
| Frontend               | http://localhost:5173                                                               |
| API docs               | http://127.0.0.1:8000/docs                                                          |
| Flower                 | http://127.0.0.1:5555                                                               |
| API key                | `changeme-local-dev-key`                                                            |
| Demo crawl seed        | `https://quotes.toscrape.com/` (depth 1, max 12)                                    |
| Search term            | `module` (or `Albert Einstein quote` once reindexed)                                |
| Ask #1                 | `What does the pass statement do in Python?`                                        |
| Ask #2                 | `What did Albert Einstein say about the world?`                                     |
| Ask #3 (refusal)       | `What is the capital city of Brazil?`                                               |
| Force-reindex a domain | `docker compose exec -T api python -m ragcrawl.cli reindex --domain <host> --force` |
| Headline number        | Hybrid/semantic 0.90 Recall@5 vs keyword 0.20                                       |

**Recording tips**

- If splitting into multiple videos: Segments A+D (+E) make one video
  ("overview + demo"); Segments B+C make a second ("code and structure
  tour"). Each stands alone.
- Record the crawl section and speed it up in edit — the rate limiter makes
  it intentionally slow in real time.
- Ask one throwaway question off-camera first; the very first one pays a
  model-load cost.
- Keep the browser at ~1400px wide so the dashboard grid doesn't reflow.
- **Commit this file if you want to keep it** — untracked files can be wiped
  by a "discard changes"/clean action in your editor's git panel, which
  happened to this exact file once already this session.
