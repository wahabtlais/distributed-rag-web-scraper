# Operator Runbook

How to run, scale, and recover the system. Sections marked **[PENDING]**
describe the intended mechanism from `ARCHITECTURE.md` / `IMPLEMENTATION_PLAN.md`
but the underlying component doesn't exist yet — each names the task that
will complete it.

## Setup

**[PENDING Task 1.1/1.6]**

1. `cp .env.example .env` and fill in real values (never commit `.env`).
2. Bring up infrastructure: `make up` (currently a placeholder — becomes
   `docker compose up -d` once `docker-compose.yml` exists).

## Starting the System

**[PENDING Task 1.12 / 11.1]**

- Full stack: `make up`, or `make demo` for the one-command seeded demo path.
- Scale a role independently, e.g. fetch workers:
  `docker compose up --scale fetch-worker=8` (the mechanism behind the F9
  horizontal-scaling demonstration — `ARCHITECTURE.md` §17.1).

## Stopping the System

**[PENDING Task 1.6/1.12]**

- `make down` (becomes `docker compose down`).
- Workers drain gracefully on `SIGTERM`: stop accepting new tasks, finish
  in-flight work within a grace period, then exit (`ARCHITECTURE.md` §10.1).

## Troubleshooting

**[PENDING Phase 2+]** Once implemented, checks in this order:

| Symptom | Likely cause | Check |
|---|---|---|
| `/ready` returns 503 | Postgres or Redis unreachable | `docker compose ps`; container health checks |
| A domain stops being crawled | Circuit breaker open | `GET /domains/{host}` — breaker state (Task 7.7) |
| Crawl progress stalled | Queue backlog on one role | Flower / `GET /stats` — queue depths (Task 1.12, 7.6) |
| Task keeps failing silently | Landed in the DLQ | `GET /dlq` grouped by `error_type` (Task 2.9, 7.7) |

## Logs

**[PENDING Task 1.2]**

- Structured JSON logs (`structlog`), one `trace_id` propagated from
  API request → task → subtask, so a single request can be grepped across
  every service it touched (`ARCHITECTURE.md` §7.17).
- `make logs` (currently a placeholder — becomes `docker compose logs -f`).

## Recovery

**[PENDING Phase 2]**

- **Dead-letter queue:** inspect via `GET /dlq`, replay via
  `POST /dlq/{id}/requeue` once the root cause is fixed (Task 2.9, 7.7).
- **Circuit breaker stuck open:** reset via the admin CLI (Task 5.5/`cli/admin.py`)
  once the target site is confirmed reachable again.
- **Redis flushed:** no data loss — Postgres is the durable source of truth
  for everything except in-flight queue messages and ephemeral coordination
  state (rate-limit tokens, dedupe sets); AOF persistence additionally
  protects queued messages themselves.
- **Postgres unavailable:** tasks retry with backoff until it returns; no
  manual intervention needed unless the outage exceeds the retry budget.

## Future Operational Notes

Deferred by design (`ARCHITECTURE.md` §21, Operations) — not gaps, but
consciously out of scope for this build: OpenTelemetry tracing across roles,
Prometheus/Grafana with SLO-based alerting, scheduled chaos testing,
blue/green deploys, and multi-tenant quotas/isolation.
