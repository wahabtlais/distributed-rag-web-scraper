"""Celery application: broker wiring, queue topology, reliability settings
(IMPLEMENTATION_PLAN.md Task 1.10, ARCHITECTURE.md §9).
"""

from celery import Celery
from kombu import Queue

from ragcrawl.core.config import get_settings

settings = get_settings()

app = Celery("ragcrawl", broker=settings.redis_url, backend=settings.redis_url)

# Four work queues + one terminal, unconsumed queue (§9.1). q.dlq has no
# task_routes entry below — nothing routes to it yet because the on_failure
# hook that would (tasks/dlq.py) doesn't exist until Phase 2; it's declared
# now so the topology from §9.1 is complete and real from day one.
app.conf.task_queues = (
    Queue("q.fetch", queue_arguments={"x-max-priority": 10}),
    Queue("q.render", queue_arguments={"x-max-priority": 10}),
    Queue("q.process", queue_arguments={"x-max-priority": 10}),
    Queue("q.embed", queue_arguments={"x-max-priority": 10}),
    Queue("q.dlq"),
)


#! Routing and per-task time limits
# Task-name-pattern -> queue. Modules under these names don't exist until
# Phase 2 (fetcher/render/process/index tasks); routing by name now means
# zero changes needed here when they land.
app.conf.task_routes = {
    "ragcrawl.tasks.fetch.*": {"queue": "q.fetch"},
    "ragcrawl.tasks.render.*": {"queue": "q.render"},
    "ragcrawl.tasks.process.*": {"queue": "q.process"},
    "ragcrawl.tasks.index.*": {"queue": "q.embed"},  # index_version -> embed-worker
    "ragcrawl.tasks.app.ping": {"queue": "q.fetch"},
}

# Per-role time limits (§10.5's profiles): fetch/process are short and
# network/CPU-bound; render gets the generous 300s §9.4 explicitly uses as
# the "longest task" that visibility_timeout must exceed; embed batches
# get a little more room than fetch/process. Soft limit fires first so a
# task can clean up before the hard kill.
app.conf.task_annotations = {
    "ragcrawl.tasks.fetch.*": {"time_limit": 120, "soft_time_limit": 100},
    "ragcrawl.tasks.render.*": {"time_limit": 300, "soft_time_limit": 270},
    "ragcrawl.tasks.process.*": {"time_limit": 120, "soft_time_limit": 100},
    "ragcrawl.tasks.index.*": {"time_limit": 180, "soft_time_limit": 150},
}


#! The reliability settings this whole task exists for
app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Default for anything NOT covered by task_annotation (e.g. ping).
    task_time_limit=30,
    task_soft_time_limit=20,
    result_expires=3600,  # bound result-backend growth in Redis
    broker_transport_options={
        # Must exceed the longest annotated time_limit (300s, render) or a
        # slow-but-still-running task get redelivered mid-execution and
        # you get silent duplicate work (§9.4's "heisenbug" warning).
        "visibility_timeout": 600,
        "priority_steps": list(range(10)),
        "sep": ":",
        "queue_order_strategy": "priority",
    },
)


#! The verification task
@app.task(name="ragcrawl.tasks.app.ping")  # type: ignore[untyped-decorator]
def ping() -> str:
    """Round-trip verification task — no domain logic, just proves the
    broker/backend/queue wiring above actually works end to end."""
    return "pong"


#! Task module registration. `celery -A ragcrawl.tasks.app worker/beat`
#! only ever imports *this* module by default — a task decorated in a
#! module nobody imports is never registered on `app`, and would silently
#! sit undispatchable in its queue forever. These imports are what make
#! real `celery worker`/`celery beat` processes (entrypoint.sh) actually
#! see fetch_page/render_page/etc.; pytest happens to import each task
#! module directly too, which is why this gap wasn't caught by the test
#! suite until Task 2.16 needed a real `celery beat` process to exist.
#! Deliberately at the bottom, after `app` is fully defined — fetch.py and
#! render.py import `app` back from this module, which would be a
#! circular import if this block were above their own definitions.
from ragcrawl.tasks import beat, dlq, fetch, index, process, render  # noqa: E402, F401
