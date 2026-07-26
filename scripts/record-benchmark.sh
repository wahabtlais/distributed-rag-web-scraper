#!/bin/sh
# scripts/record-benchmark.sh — scales fetch-worker to $WORKERS and records
# one benchmark run (IMPLEMENTATION_PLAN.md Task 2.18). Invoked via
# `make benchmark WORKERS=n`.
#
# 127.0.0.1, not localhost, for the host-side DATABASE_URL/REDIS_URL
# overrides — see docs/RUNBOOK.md and docs/DECISIONS.md (2026-07-25): on
# Windows+Docker Desktop, `localhost` pays a multi-second IPv6-then-fallback
# tax per connection that `127.0.0.1` does not.

set -eu

WORKERS="${WORKERS:-2}"
PAGES_PER_DOMAIN="${PAGES_PER_DOMAIN:-60}"
SYNTHETIC_DOMAINS="${SYNTHETIC_DOMAINS:-3}"

log() {
    printf '[benchmark] %s\n' "$1" >&2
}

log "bringing up postgres + redis"
docker compose up -d postgres redis

log "scaling fetch-worker to ${WORKERS} replicas"
docker compose up -d --scale "fetch-worker=${WORKERS}" fetch-worker

log "waiting for fetch-worker replicas to report healthy"
sleep 5

log "running benchmark: ${WORKERS} workers, ${SYNTHETIC_DOMAINS} domains x ${PAGES_PER_DOMAIN} pages"
DATABASE_URL="postgresql+psycopg://ragcrawl:postgres@127.0.0.1:5432/ragcrawl" \
REDIS_URL="redis://127.0.0.1:6379/0" \
API_KEY="${API_KEY:-changeme-local-dev-key}" \
python -m ragcrawl.cli benchmark \
    --workers "${WORKERS}" \
    --synthetic-domains "${SYNTHETIC_DOMAINS}" \
    --pages-per-domain "${PAGES_PER_DOMAIN}"

log "done — see benchmarks/results/"
