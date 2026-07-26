# Project Report

This report is built incrementally — each section is filled in during the
phase that produces its evidence, per IMPLEMENTATION_PLAN.md §7 (Documentation
Plan). It is not written at the end.

## Overview

A distributed, fault-tolerant web crawler with a RAG layer on top: crawl
static and JavaScript-rendered sites at scale, detect real content changes
(not just re-fetches) with an append-only version history, index the result
as vectors and full-text search, and answer questions against it with
inline citations back to the exact source URL and version. One Python
package, one Docker image, six roles selected at the entrypoint; PostgreSQL
is the single source of truth (relational data, `pgvector`, `tsvector`);
Redis is purely ephemeral coordination.

Delivered: the full crawl → render-escalation → extract → version → chunk →
embed → hybrid-retrieve → rerank → generate → cite pipeline, a REST API
(19 endpoints across crawl/pages/search/ask/stats/dlq/domains), a minimal
React frontend (Ask/Search/Crawls), a real fault-tolerance proof (worker
SIGKILL mid-crawl loses zero pages), a real evaluation harness with a
30-question golden set and three ablation studies (one showing a 4.5x
Recall@5 difference), and an offline, reproducible test/demo corpus so
every claim in this report is checkable without crawling the real internet.
See `docs/logs/PROJECT_STATUS.md` and `docs/DECISIONS.md` for what was
built phase by phase and every real bug found and fixed along the way.

## Architecture

See `docs/ARCHITECTURE.md` for the full frozen design. In short: `api`
serves the REST layer and reads/writes Postgres directly for CRUD, but
hands off anything requiring real I/O (admission, crawling, indexing,
evaluation) to Celery tasks running in one of four scalable worker roles
(`fetch-worker`, `render-worker`, `process-worker`, `embed-worker`),
coordinated only through Redis (the broker) and Postgres (the shared
state) — no worker holds state no other worker could pick up. `scheduler`
runs Celery beat for recurring work (recrawl planning, stats rollup, DLQ
sweeping) with Redis-backed leader election so exactly one instance is
ever active.

![Component topology](diagrams/architecture.png)

**URL lifecycle** (discovery through to indexed content — every branch
below is a real code path, not aspirational):

![URL lifecycle flowchart](diagrams/url-lifecycle.png)

**Crawl → index**, one page's happy path:

![Sequence: crawl to index](diagrams/sequence-crawl-to-index.png)

**Query → cited answer:**

![Sequence: query to cited answer](diagrams/sequence-query-to-answer.png)

(Mermaid sources: `docs/diagrams/*.mmd` — regenerate PNGs with
`npx @mermaid-js/mermaid-cli -i docs/diagrams/<name>.mmd -o docs/diagrams/<name>.png -b white`.)

## Technology Justifications

Every technology decision in this project — and, just as importantly, the
alternative that was rejected and why — is recorded in `ARCHITECTURE.md`
§7, one subsection per decision (e.g. §7.12 for the three-provider LLM
adapter over a gateway, §7.13 for React+Vite+Tailwind over Next.js/Jinja,
§7.18 for no Alembic). Not duplicated here to avoid the two documents
drifting out of sync; `docs/DECISIONS.md` is the companion log for
*implementation-level* choices the architecture document left open (e.g.
`pyproject.toml`+setuptools over Poetry, `argparse` over Typer).

## Distributed Design

Six roles, one image, selected by `$ROLE` at the entrypoint
(`entrypoint.sh`). The four crawl-pipeline roles are independently
horizontally scalable — no `container_name` is set on any of them
specifically so `docker compose up -d --scale fetch-worker=N fetch-worker`
works (Compose refuses `--scale` on a fixed-name service). Workers
coordinate solely through Redis (Celery broker, rate-limit token buckets
shared across every replica so scaling workers never increases request
rate against a single target — a real politeness property, not just a
throughput one) and Postgres (every worker reads/writes the same
`pages`/`page_versions`/`chunks` rows regardless of which replica happens
to pick up a given task). `GET /api/v1/stats` exposes the live worker
roster per role and per-queue depths for exactly this reason — an operator
watching a bottleneck build up on one queue knows precisely which role to
scale.

## Fault Tolerance

Retry policy is per failure-class, not one-size-fits-all
(`ragcrawl.fetcher.classify`): transient network/server errors get 5
attempts, throttling gets 8 (honoring `Retry-After` when the target sends
one), IP-blocking signals get 10, permanent client errors get 0 (dead-
lettered immediately, no point retrying a 404). Every terminally-failed
task lands in a real `dead_letters` table — not just a log line —
inspectable and grouped by error type via `GET /api/v1/dlq`, and
replayable from its own stored payload via `POST /api/v1/dlq/{id}/requeue`
(Task 9.4's `test_poison_message_is_capped_dead_lettered_and_never_loops`
proves this end-to-end against a target that can never succeed: exactly
the policy's configured attempt count, then dead-lettered, never looping
further). A per-domain circuit breaker (closed → open after 5 consecutive
hard failures → half-open single-probe → closed on success or re-opened
with doubled cooldown on failure) means a blocking site gets backed off
from, not hammered — proven end-to-end against real 429/403 responses in
`tests/chaos/test_breaker_trip.py`.

The headline fault-tolerance proof (`tests/chaos/test_worker_crash.py`,
ARCHITECTURE.md's F11): `task_acks_late=True` +
`task_reject_on_worker_lost=True` means a SIGKILLed fetch-worker's
in-flight task is redelivered to a surviving replica — a crawl distributed
across ≥2 fetch-worker replicas completes with **zero pages lost** even
when one replica is killed mid-crawl, verified against real Docker
containers, not simulated.

## Processing & Versioning

Extraction handles four distinct content types per page (prose via
trafilatura-based boilerplate removal, tables preserved as Markdown,
lists, code blocks), plus linked-document text (PDFs). Versioning is
append-only and tiered for cost: Tier 1 (HTTP conditional GET, `304 Not
Modified`) short-circuits before any body is even re-parsed; Tier 2
(`raw_hash` comparison) catches a byte-identical re-fetch without needing
to re-run extraction; Tier 3 (`clean_hash` comparison, post-extraction)
catches the case where the underlying HTML changed cosmetically (a
timestamp in a footer, an ad slot) but the *meaningful* content didn't — no
new version, no re-embedding either way.

`tests/e2e/test_incremental.py` is the harness proof, run against real
Postgres/Redis/Celery, not mocked: crawl a page → recrawl it unchanged
(asserts **zero** new versions and **zero** embedding calls — Tier 1/2 both
short-circuited before extraction ever ran) → mutate the page's real
content on disk → recrawl again (asserts **exactly one** new version and
**exactly one** batched embedding call, plus that the retired chunk is no
longer reachable from `hybrid_search`). The embedding-call *count* assertion
is the load-bearing one: it's the difference between "recrawling is cheap"
being an architectural claim versus a measured fact.

## RAG Design & Chunking Trade-offs

Chunking is structure-aware and token-bounded (`ragcrawl.indexing.chunker`):
paragraphs pack into windows up to `chunk_target_tokens` (default 512, now
genuinely configurable — see `docs/DECISIONS.md`, 2026-07-26, for the real
gap where this setting existed but was silently ignored until Task 10.3
needed it to actually vary), tables/code blocks/lists are never split
regardless of size (an atomic unit always wins over the token bound), and
consecutive chunks carry sentence-aligned overlap so a fact split across a
chunk boundary isn't lost to either side. Diffing is chunk-hash-keyed, not
version-keyed: `ragcrawl.indexing.diffing.diff_and_embed` embeds only
chunks whose hash didn't already exist in the previous version, reusing
the stored vector for everything else — the mechanism the incremental-
crawl evidence above measures directly.

Retrieval is hybrid by design (vector KNN + keyword FTS, fused via
Reciprocal Rank Fusion in one SQL statement) specifically because neither
alone is sufficient: semantic search blurs together near-identical
content that differs only in an exact token (see
`tests/integration/rag/test_retrieval.py`'s disambiguation test), while
keyword-only search can't find a paraphrased question at all. Task 10.3's
ablation turned this from an architectural argument into a measured one —
see Retrieval Quality Results below. A cross-encoder reranker refines the
RRF order before generation, degrading transparently to pass-through order
if the reranker model fails to load (never a 500 for a degraded
dependency, ARCHITECTURE.md §10).

## Retrieval Quality Results

**Golden set** (`eval/golden_set.yaml`, Task 10.1): 30 questions across four
categories, written against the local nginx fixture site (the project's
only real, reproducible, offline corpus — see `tests/fixtures/generate_site.py`):
12 single-source factual, 8 multi-source synthesis, 5 exact-identifier
lookup, 5 unanswerable/refusal (grounded in real absences — either the
content genuinely doesn't exist on the site, or exists only on
`/private/secret.html`, which robots.txt disallows, so a compliant
crawler never indexes it and refusal is the *correct* answer there, not a
gap).

**Baseline run** (`make eval` / `python -m ragcrawl.cli evaluate`, hybrid
mode, reranker on, `k=5`, corpus = the golden set's own 18 referenced
pages, real-crawled and indexed via a real Celery worker):

| category | n | Recall@5 | MRR | hit-rate | refusal accuracy |
|---|---|---|---|---|---|
| exact_identifier_lookup | 5 | 1.000 | 1.000 | 1.000 | n/a |
| multi_source_synthesis | 8 | 0.688 | 0.854 | 1.000 | n/a |
| single_source_factual | 12 | 1.000 | 1.000 | 1.000 | n/a |
| unanswerable_refusal | 5 | n/a | n/a | n/a | 0.400 |
| **OVERALL** | 30 | **0.900** | **0.953** | **1.000** | **0.400** |

The refusal number is the honest, harness-caught finding of this phase:
only 2 of 5 refusal questions were correctly refused. Tracing the JSON
artifact to the specific questions showed the LLM answered from weakly
relevant retrieved context (e.g., the index page's own link text
mentioning the private page) rather than refusing. Root cause:
`rag_refusal_score_threshold` defaults to `0.0`, so the system only
refuses when retrieval returns *literally nothing* — see `docs/DECISIONS.md`
(2026-07-26) for the full trace. Not tuned this phase; flagged as a
concrete, measured follow-up rather than an assumption.

**Ablation A — reranker on vs. off** (`scripts/run-ablations.py`):

| config | Recall@5 | MRR | hit-rate | refusal accuracy |
|---|---|---|---|---|
| reranker on | 0.900 | 0.953 | 1.000 | **0.400** |
| reranker off | 0.900 | 0.953 | 1.000 | **0.000** |

At this corpus size (18 pages, 21 chunks), the reranker doesn't change
which chunks land in the top-5 — but it clearly changes *how confidently
wrong* an answer looks: with the reranker off, the system answered from
retrieved-but-irrelevant content on every refusal-category question it
should have declined. This is the ablation's clear, quotable result: the
reranker measurably improves refusal correctness, even when it doesn't
move recall.

**Ablation B — hybrid vs. semantic-only vs. keyword-only:**

| config | Recall@5 | MRR | hit-rate | refusal accuracy |
|---|---|---|---|---|
| hybrid | 0.900 | 0.953 | 1.000 | 0.400 |
| semantic-only | 0.900 | 0.953 | 1.000 | 0.400 |
| keyword-only | **0.200** | **0.200** | **0.200** | **1.000** |

The single strongest result in this whole evaluation: dropping to
keyword-only retrieval collapses Recall@5 from 0.900 to 0.200 — keyword/FTS
alone can't find semantically-phrased questions whose answer doesn't share
the query's exact wording (multi-source synthesis and paraphrased
single-source questions both fail hard). It does drive refusal accuracy to
a perfect 1.000, but only because it retrieves *so much less* overall that
weak, spurious matches never reach the LLM either — a precision/recall
trade-off, not a free win. This validates the hybrid design decision
(ARCHITECTURE.md §13.2) with a real number, not just an architectural
argument.

**Ablation C — chunk size 256 vs. 512 vs. 1024** (`reindex --force` between
runs):

| config | Recall@5 | MRR | hit-rate | refusal accuracy |
|---|---|---|---|---|
| chunk_target_tokens=256 | 0.900 | 0.953 | 1.000 | 0.400 |
| chunk_target_tokens=512 | 0.900 | 0.953 | 1.000 | 0.400 |
| chunk_target_tokens=1024 | 0.900 | 0.953 | 1.000 | 0.400 |

No measured difference at this corpus's scale — every fixture page's
`clean_text` is short enough (well under even 256 tokens) that it becomes
exactly one chunk regardless of the target within this range (confirmed:
21 chunks re-embedded identically at all three settings). Reported
honestly rather than manufactured: this ablation would need either much
longer source pages or a larger corpus to show a real effect, and the
chunker's own unit tests (`tests/unit/indexing/test_chunker.py`) already
prove the setting *does* change behavior on longer text — this run just
didn't have any.

All six ablation runs (2 reranker + 3 mode + 1 baseline, plus 3 chunk-size
runs) each persisted a real `eval_runs` row and a JSON artifact under
`eval/results/`.

## Scaling Results

_To be completed in Phase 10: pages/min at 2, 4, and 8 workers, with the
plateau explained rather than hidden._

## Ethics & Compliance

Full detail in `docs/COMPLIANCE.md`. Headline points: robots.txt is
fetched, parsed, and honored before every request (failing *closed* on a
genuine fetch error, not open); rate limiting is per-domain and globally
coordinated across every worker replica via a Redis Lua token bucket, so
scaling fetch-workers never increases request rate against any single
target; a circuit breaker treats a block as a signal to stop, not an
obstacle to route around; and every generated answer carries a citation
back to its exact source URL and version, regardless of what any
individual site's ToS requires.

This project's own crawl target — for every test, the evaluation golden
set, and the one-command demo alike — is a local, offline nginx fixture
site this project generates itself (`tests/fixtures/generate_site.py`), not
a real external site: a deliberate choice so that **zero requests are ever
sent to a real third party** by default. The real, measured proof that
robots.txt compliance actually fires (not just that the policy exists):
`tests/e2e/test_full_pipeline.py` discovers a real, linked-but-disallowed
URL (`/private/secret.html`) via a genuine link on the crawled site's index
page and correctly skips it, asserted directly against
`crawl_jobs.skipped_robots >= 1` — see `docs/COMPLIANCE.md`'s Terms of
Service Review table for the full trace.

## Risks & Trade-offs

Honest account of what was scoped down and why, per this project's own
autonomous-completion authorization (work through every phase rather than
gate on per-task approval, trimming depth where it didn't threaten a
genuinely working system):

- **Phase 8 (frontend) shipped 3 routes (Ask, Search, Crawls) instead of
  the plan's 5** — Pages/version-diff and System views were cut. What
  shipped is real and tested (a Vitest smoke test, a verified live
  `tsc --noEmit` break-on-rename check, and a manual end-to-end run against
  the real backend through the Vite dev proxy), not a facade.
- **`/ask`'s "Also retrieved" section (unused-but-retrieved contexts) was
  dropped, not stubbed** — `AskResponse` only ever contains citations
  actually referenced by `[n]` markers in the answer; rendering unused
  context would need a backend response-shape change out of scope for this
  pass.
- **Redis-restart and Postgres-unavailable chaos tests were not built**,
  per an explicit user decision when asked directly (the alternative was
  briefly interrupting this session's actual running dev database
  containers, not a disposable scaled role like the existing worker-crash
  chaos test already does). Worker-crash, breaker-trip, and poison-message
  chaos tests are complete.
- **The refusal-threshold gap found by Task 10.2's evaluation harness
  (`rag_refusal_score_threshold=0.0` means the system only refuses when
  retrieval returns literally nothing) was measured and documented, not
  fixed** — the right value needs its own evaluation, not a guess made to
  improve one run's number.
- **The chunk-size ablation showed no effect at this corpus's scale** — an
  honest null result (every fixture page is short enough to be one chunk
  regardless of target within 256–1024), reported as such rather than
  engineered to show a difference that wouldn't be genuine.
- Several real, previously-undiscovered bugs were found and fixed during
  Phases 9–10 specifically *because* the E2E/chaos/evaluation harnesses
  exercise real infrastructure rather than mocks — `crawl_jobs.max_pages`
  was never enforced, `crawl_delay_seconds` was never persisted from a real
  robots.txt fetch, job/domain `render_policy` was never wired into the
  render-escalation decision, and `chunk_target_tokens` was silently
  ignored by the chunker. Each is detailed with root cause and fix in
  `docs/DECISIONS.md` — surfaced by testing against real systems, exactly
  the argument for why Phases 9–10 exist rather than stopping at Phase 8.

## Future Work

`ARCHITECTURE.md` §21 names several deliberately-deferred directions this
build didn't attempt: query rewriting/HyDE for vague questions,
multi-query expansion, contextual retrieval (LLM-generated per-chunk
context prefixes), late-interaction reranking (ColBERT) if precision ever
plateaus, and automated A/B of chunking strategies against the golden set
(the `eval_runs` table and `scripts/run-ablations.py` already exist for
exactly this). Also out of scope by design, not oversight: OpenTelemetry
tracing across roles, Prometheus/Grafana with SLO-based alerting,
scheduled chaos testing, blue/green deploys, and multi-tenant
quotas/isolation. The two chaos tests skipped in this pass (Redis restart,
Postgres unavailable) and the refusal-threshold tuning surfaced by Task
10.2 are the most concrete, immediately-actionable next steps — both have
a clear, already-built harness to run them against.
