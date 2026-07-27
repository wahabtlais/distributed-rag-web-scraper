/** Crawl status vocabulary shared by the list, detail and dashboard views,
 * so a status is coloured and described identically everywhere. */
import type { Schemas } from "../api/client";
import { Badge, ProgressBar, type Tone } from "./ui/primitives";

type CrawlStatus = Schemas["CrawlStatusResponse"];

/** Statuses the API's own enum can return (ragcrawl.core.enums.CrawlJobStatus). */
export const ACTIVE_STATUSES = new Set(["queued", "running"]);
export const PAUSABLE_STATUSES = new Set(["queued", "running"]);
export const RESUMABLE_STATUSES = new Set(["paused"]);
export const CANCELLABLE_STATUSES = new Set(["queued", "running", "paused"]);

export function statusTone(status: string): Tone {
  switch (status) {
    case "completed":
      return "success";
    case "failed":
      return "danger";
    case "cancelled":
      return "neutral";
    case "paused":
      return "warning";
    case "running":
      return "info";
    default:
      return "neutral";
  }
}

export function StatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={statusTone(status)} dot>
      {status.charAt(0).toUpperCase() + status.slice(1)}
    </Badge>
  );
}

/**
 * Fetch progress as a 0–1 fraction of what the frontier has discovered.
 *
 * Honest caveat this deliberately does not hide: `discovered` grows while a
 * crawl runs (each fetched page can reveal more links), so this is
 * "fetched ÷ known-so-far", not progress toward a fixed total. The UI labels
 * it accordingly rather than implying a real ETA.
 */
export function fetchProgress(job: CrawlStatus): number {
  if (job.discovered <= 0) return 0;
  return Math.min(1, job.fetched / job.discovered);
}

/** Pages that reached a terminal processed state (content compared/stored). */
export function processedCount(job: CrawlStatus): number {
  return job.changed + job.unchanged;
}

/** Pages known but not yet fetched. */
export function remainingCount(job: CrawlStatus): number {
  return Math.max(0, job.discovered - job.fetched - job.failed - job.skipped_robots);
}

export function errorCount(job: CrawlStatus): number {
  return job.failed + job.dead_lettered;
}

/**
 * Best available start time for a job.
 *
 * BACKEND GAP: `crawl_jobs.started_at` exists on the model and is returned by
 * the API, but no code path ever writes it — it is always null. Where this
 * browser created the crawl we fall back to the locally recorded creation
 * time and label it as such, rather than rendering a permanent "—".
 */
export function resolveStartedAt(
  job: CrawlStatus,
  localCreatedAt?: string
): { iso: string | null; isLocalFallback: boolean } {
  if (job.started_at) return { iso: job.started_at, isLocalFallback: false };
  if (localCreatedAt && localCreatedAt !== new Date(0).toISOString()) {
    return { iso: localCreatedAt, isLocalFallback: true };
  }
  return { iso: null, isLocalFallback: false };
}

/** One-line description of what the job is doing right now. */
export function activityLabel(job: CrawlStatus): string {
  switch (job.status) {
    case "queued":
      return job.discovered === 0 ? "Waiting for admission" : "Queued — awaiting workers";
    case "running":
      return `Fetching — ${remainingCount(job).toLocaleString()} URL(s) still queued`;
    case "paused":
      return "Paused — queued work will drain, no new fetches";
    case "completed":
      return "Finished";
    case "cancelled":
      return "Cancelled by operator";
    case "failed":
      return "Stopped after failures";
    default:
      return job.status;
  }
}

export function CrawlProgress({ job }: { job: CrawlStatus }) {
  const progress = fetchProgress(job);
  const isActive = ACTIVE_STATUSES.has(job.status);
  return (
    <div className="space-y-1.5">
      <ProgressBar
        value={progress}
        tone={statusTone(job.status)}
        indeterminate={isActive && job.discovered === 0}
      />
      <div className="flex items-center justify-between text-xs text-slate-500">
        <span className="tabular-nums">
          {job.fetched.toLocaleString()} / {job.discovered.toLocaleString()} fetched
        </span>
        <span className="tabular-nums font-medium text-slate-600">
          {(progress * 100).toFixed(0)}%
        </span>
      </div>
    </div>
  );
}
