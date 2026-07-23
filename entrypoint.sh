#!/bin/sh
# entrypoint.sh — dispatches the shared image onto one of five roles by
# $ROLE (IMPLEMENTATION_PLAN.md Task 1.7). The sixth role, render-worker,
# is served by Dockerfile.playwright's own entrypoint (Task 1.8) — Chromium
# isn't installed in this image.
#
# Pool type and concurrency are fixed per role per ARCHITECTURE.md §9.1/§10.5
# (fetch is network-wait bound and wants gevent + high concurrency; process
# and embed are CPU/model bound and want prefork + low concurrency). These
# are architectural, not per-deployment tuning, so they're hardcoded
# defaults here rather than a Settings field — the *_CONCURRENCY env vars
# exist only to override the default for a specific deployment.
#
# `exec` on every branch replaces this shell as PID 1, so SIGTERM reaches
# the real process directly instead of being absorbed by an intermediate
# shell (required for the graceful-drain lifecycle contract in §10.1).

set -eu

log() {
    printf '[entrypoint] %s\n' "$1" >&2
}

case "${ROLE:-}" in
    api)
        log "role=api -> uvicorn"
        exec uvicorn ragcrawl.api.main:app --host 0.0.0.0 --port 8000
        ;;

    scheduler)
        log "role=scheduler -> celery beat"
        exec celery -A ragcrawl.tasks.app beat --loglevel="${CELERY_LOG_LEVEL:-info}"
        ;;

    fetch-worker)
        log "role=fetch-worker -> celery worker (pool=gevent)"
        exec celery -A ragcrawl.tasks.app worker \
            --loglevel="${CELERY_LOG_LEVEL:-info}" \
            --queues=q.fetch \
            --pool=gevent \
            --concurrency="${FETCH_WORKER_CONCURRENCY:-16}" \
            --max-tasks-per-child="${FETCH_MAX_TASKS_PER_CHILD:-1000}"
        ;;

    process-worker)
        log "role=process-worker -> celery worker (pool=prefork)"
        exec celery -A ragcrawl.tasks.app worker \
            --loglevel="${CELERY_LOG_LEVEL:-info}" \
            --queues=q.process \
            --pool=prefork \
            --concurrency="${PROCESS_WORKER_CONCURRENCY:-4}"
        ;;

    embed-worker)
        log "role=embed-worker -> celery worker (pool=prefork)"
        exec celery -A ragcrawl.tasks.app worker \
            --loglevel="${CELERY_LOG_LEVEL:-info}" \
            --queues=q.embed \
            --pool=prefork \
            --concurrency="${EMBED_WORKER_CONCURRENCY:-2}" \
            --max-tasks-per-child="${EMBED_MAX_TASKS_PER_CHILD:-200}"
        ;;

    *)
        log "ERROR: unknown ROLE '${ROLE:-<unset>}'. Expected one of: api, scheduler, fetch-worker, process-worker, embed-worker (render-worker runs from Dockerfile.playwright, Task 1.8)."
        exit 1
        ;;
esac
