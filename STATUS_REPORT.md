# Distributed RAG Web Scraper — Status Report (2026-07-26)

## What the project is
A distributed, fault-tolerant web crawler with a RAG layer: crawl static/JS-rendered
sites, detect real content changes via append-only version history, index as
vectors + full-text search, and answer questions with inline citations. Six
Celery worker roles behind one Docker image, FastAPI backend, React frontend,
Postgres+pgvector, Redis for coordination.

## Implementation status: all 11 planned phases coded
- Phases 1-8: crawling core (frontier, fetcher, extract, versioning, indexing),
  hybrid RAG engine (RRF retrieval, reranking, citations, LLM adapter), FastAPI
  surface (19 endpoints), React frontend. **Fully built.**
- Phase 9: offline nginx fixture-site e2e tests, chaos tests (worker crash,
  circuit breaker trip, poison message/DLQ), coverage gates, CI. **Built and
  verified today with real numbers** (see below).
- Phase 10: 30-question golden evaluation set, real evaluation harness,
  3 ablation studies (headline finding: keyword-only retrieval collapses
  Recall@5 from 0.90 to 0.20 vs hybrid — validates the hybrid-retrieval
  architecture decision with a number). **Live scaling benchmark (2/4/8
  workers) NOT completed** — see Known Gaps.
- Phase 11: README, runbook, compliance doc, 4 architecture/sequence diagrams
  (rendered PNGs), written report. **One-command demo (`make demo`) currently
  being live-verified** — in progress as of this report.

## Real bugs found and fixed today (via actually running the infrastructure, not just unit tests)
1. **Docker images pulled ~2GB of unused NVIDIA CUDA libraries** per image
   (plain `pip install torch` defaults to the GPU build on Linux, even though
   every container here is CPU-only). Fixed with a CPU-only wheel pre-install;
   images dropped to ~2.45GB each.
2. **Every worker role loaded `sentence-transformers`/`torch` at startup**
   (~500MB baseline), even roles that never touch embeddings — because Celery
   task registration eagerly imports every task module. Fixed with a lazy
   import inside the one function that actually needs it; `fetch-worker`
   memory dropped from ~500MB to ~100MB baseline.
3. **Major crawler correctness bug**: the rate-limit/circuit-breaker admission
   check was a one-shot gate — any URL that didn't get a token *immediately*
   was silently and permanently dropped (never fetched, never marked failed,
   never dead-lettered, never retryable). This affected real crawling, not
   just the benchmark — any crawl job with more seed/discovered URLs than a
   domain's burst capacity would silently lose most of them. **Fixed properly**
   with a retry mechanism (dedupe-unmark + a bounded `retry_admission` Celery
   task), verified working end-to-end.
4. **Smaller, still-open issue**: `admit_seed_urls`'s 30s Celery hard time
   limit is too tight for looping through many seed URLs in one task
   invocation — found while verifying fix #3, not yet fixed (documented).
5. **Coverage gates were unmeasured placeholders** (`fail_under=40`/`60%`,
   never checked against reality). Ran the full suite for real: **430/430
   tests passing**, **85% overall coverage** (95% frontier/, 100% versioning/,
   93% indexing/). Tightened gates to 80%/90%/95%/85% so they actually mean
   something. Also fixed one test that had drifted from a schema change
   (`EvalRun`'s metric columns became non-nullable, a test wasn't updated).

## Deliberate architecture override (explicit user instruction)
The project's frozen architecture doc specifies three *direct* LLM provider
adapters (Anthropic/OpenAI/Ollama) and explicitly rejects a gateway/router
approach. The user explicitly authorized overriding this to use **OpenRouter**
(funded with real credits) regardless of that constraint, given time pressure.
Implemented narrowly — the existing OpenAI adapter now accepts a `base_url`,
pointed at OpenRouter when `OPENROUTER_API_KEY` is set — rather than building
a new gateway abstraction. Verified end-to-end with a real completion call.

## Known gaps / not completed
- **Task 10.4 (live scaling benchmark, 2/4/8 workers × 3 runs each)**: not
  completed — ran out of time after fixing bugs #1-4 above, which the
  benchmark run itself surfaced. `docs/REPORT.md`'s "Scaling Results" section
  is still a placeholder.
- **Video recording**: cannot be produced by the AI assistant — no
  audio/video capability. Needs to be recorded by the user.
- **Ethics/compliance report section**: solid on robots.txt/rate-limiting/
  citations, but the project deliberately crawls *only* a self-generated
  offline fixture site, never real external sites — open question whether
  the assignment rubric expects a demonstration against at least one real,
  permissive site.
- **Task 11.7 (final review, v1.0.0 tag)**: not started.
- Everything above is currently **uncommitted** in the working tree (one
  big feature branch pushed to GitHub as a PR against `main`, per user's
  earlier request to keep branching simple given time constraints).

## Right now, in progress
Running `make demo` for the first live, end-to-end verification: fixture
site generated, full Docker stack rebuilding (picking up all fixes above),
then bootstrap + seed a real crawl, then a real `/ask` query through
OpenRouter to prove the whole pipeline works. Will report the result once
the build finishes.
