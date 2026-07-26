"""One-command demo seeding — `make demo` (IMPLEMENTATION_PLAN.md Task 11.1).

Reads ``config/sites.yaml``'s ``demo_seeds`` section and dispatches a real
crawl of each entry, then waits for it to settle. Deliberately points at
the local nginx fixture site by default (not a real external site), so
the demo works offline, from a clean clone, without crawling anything
this project doesn't itself own (ARCHITECTURE.md §19).
"""

import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.enums import RenderPolicy
from ragcrawl.core.models import CrawlJob
from ragcrawl.tasks.fetch import admit_seed_urls

_DEFAULT_SITES_PATH = Path("config/sites.yaml")
_POLL_TIMEOUT_SECONDS = 120.0
_SETTLE_WINDOW_SECONDS = 3.0


@dataclass(frozen=True)
class DemoSeed:
    name: str
    seed_urls: list[str]
    max_depth: int | None
    max_pages: int | None
    render_policy: RenderPolicy


def load_demo_seeds(path: Path = _DEFAULT_SITES_PATH) -> list[DemoSeed]:
    """Parses ``config/sites.yaml``'s ``demo_seeds`` section. A missing
    file or section is not an error — just nothing to seed."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return [
        DemoSeed(
            name=entry["name"],
            seed_urls=list(entry["seed_urls"]),
            max_depth=entry.get("max_depth"),
            max_pages=entry.get("max_pages"),
            render_policy=RenderPolicy(entry.get("render_policy", "auto")),
        )
        for entry in data.get("demo_seeds", [])
    ]


def _wait_for_settle(
    session_factory: sessionmaker[Session], job_id: uuid.UUID, *, name: str, timeout: float
) -> None:
    deadline = time.monotonic() + timeout
    last_total = -1
    stable_since = time.monotonic()
    while time.monotonic() < deadline:
        with session_factory() as session:
            job = session.get(CrawlJob, job_id)
            assert job is not None
            total = job.fetched + job.failed + job.skipped_robots
        if total != last_total:
            last_total = total
            stable_since = time.monotonic()
            print(f"  {name}: {total} page(s) settled so far...")
        if total > 0 and time.monotonic() - stable_since > _SETTLE_WINDOW_SECONDS:
            return
        time.sleep(1.0)
    print(f"  {name}: timed out after {timeout}s waiting to settle — check `make logs`.")


def seed_and_wait(seed: DemoSeed, *, timeout: float = _POLL_TIMEOUT_SECONDS) -> uuid.UUID:
    settings = get_settings()
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)

    job_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            CrawlJob(
                id=job_id,
                name=seed.name,
                seed_urls=seed.seed_urls,
                max_depth=seed.max_depth,
                max_pages=seed.max_pages,
                render_policy=seed.render_policy,
            )
        )
        session.commit()

    admit_seed_urls(str(job_id), seed.seed_urls)
    _wait_for_settle(session_factory, job_id, name=seed.name, timeout=timeout)
    return job_id


def main() -> None:
    seeds = load_demo_seeds()
    if not seeds:
        print("No demo_seeds configured in config/sites.yaml — nothing to seed.")
        return
    for seed in seeds:
        print(f"Seeding: {seed.name} ({len(seed.seed_urls)} seed URL(s))")
        job_id = seed_and_wait(seed)
        print(f"  done — crawl job {job_id}")


if __name__ == "__main__":
    main()
