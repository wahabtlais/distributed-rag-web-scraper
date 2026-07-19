# Distributed RAG-Based Web Scraper Framework

A distributed, fault-tolerant web scraping framework with a Retrieval-Augmented
Generation (RAG) layer on top. The system crawls static and JavaScript-rendered
sites at scale, cleans and versions the extracted content, indexes it as
vectors, and exposes it through a REST API and web UI — including a
question-answering endpoint that returns generated answers grounded in the
scraped corpus with citations back to specific source URLs.

## Architecture Summary

The system is a modular monolith with distributed execution: one Python
package and one Docker image, with each container's role (API, scheduler,
fetch/render/process/embed workers) selected by entrypoint at runtime.
PostgreSQL is the single source of truth for relational data, vectors
(pgvector), and keyword search (`tsvector`); Redis is used only for ephemeral
coordination — task queuing, rate-limit tokens, dedupe sets, and circuit
breaker state. Workers are stateless and coordinate solely through the queue
and the shared database, so any worker can process any task and crashed work
is never lost.

See `IMPLEMENTATION_PLAN.md` for the full phased build plan.

## Technology Stack (Planned)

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
| HTML parsing | selectolax, BeautifulSoup4/lxml, trafilatura |
| PDF extraction | pypdf |
| Embeddings | `BAAI/bge-small-en-v1.5` (sentence-transformers) |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| LLM | Anthropic / OpenAI / Ollama (provider adapter) |
| Frontend | React 18 + Vite + TypeScript + Tailwind + TanStack Query |
| Containers | Docker + Docker Compose |
| CI | GitHub Actions |

## Project Status

Phase 0 – Planning & Initialization

## Repository Structure (Current)

```text
distributed-rag-web-scraper/
├── README.md
├── LICENSE
├── .gitignore
├── .dockerignore
├── .editorconfig
├── backend/
├── benchmarks/
├── config/
├── docs/
│   ├── architecture/
│   ├── benchmarks/
│   ├── logs/
│   ├── report/
│   ├── screenshots/
│   └── videos/
├── eval/
├── frontend/
├── scripts/
└── tests/
```

## Quickstart

Coming Soon
