# Project Report

This report is built incrementally — each section is filled in during the
phase that produces its evidence, per IMPLEMENTATION_PLAN.md §7 (Documentation
Plan). It is not written at the end.

## Overview

_To be completed in Phase 0/11: project summary, goals, and what was
delivered._

## Architecture

_To be completed in Phase 1: architecture summary, diagram, and links to
`ARCHITECTURE.md`._

## Technology Justifications

_To be completed starting Phase 1: each technology choice with the
rejected alternative(s), per ARCHITECTURE.md §7._

## Distributed Design

_To be completed in Phase 2: queue topology, worker statelessness, and
evidence of horizontal scaling (worker roster, Flower screenshots)._

## Fault Tolerance

_To be completed in Phase 2: retry/backoff policy, dead-letter queue,
circuit breaker, and the worker-crash chaos test result._

## Processing & Versioning

_To be completed in Phases 3–4: multi-content-type extraction and the
append-only versioning/incremental-crawl evidence (zero spurious versions on
an unchanged recrawl, exactly one version on a real edit)._

## RAG Design & Chunking Trade-offs

_To be completed in Phases 5–6: chunking strategy trade-off discussion,
hybrid retrieval, reranking, and the incremental re-embedding evidence
(one edit → one embedding call, not the whole page)._

## Retrieval Quality Results

_To be completed in Phase 10: golden-set Recall@5, MRR, hit-rate, and
ablation study results (reranker on/off, hybrid vs. single-mode, chunk size)._

## Scaling Results

_To be completed in Phase 10: pages/min at 2, 4, and 8 workers, with the
plateau explained rather than hidden._

## Ethics & Compliance

_To be completed in Phase 11: cross-reference to `COMPLIANCE.md`, with real
skipped-URL counts from actual crawls._

## Risks & Trade-offs

_To be completed in Phase 11: honest account of what was cut and why, per
IMPLEMENTATION_PLAN.md §9._

## Future Work

_To be completed in Phase 11: summary of `ARCHITECTURE.md` §21 (Future
Improvements) in the context of what was actually built._
