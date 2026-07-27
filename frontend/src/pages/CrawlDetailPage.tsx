/** Crawl detail / monitoring view (Priority 3).
 *
 * Composed entirely from real endpoints:
 *   GET /crawl/{id}          — metadata, status, counters, timings
 *   GET /pages?job_id=…      — pages this job produced
 *   GET /dlq?job_id=…        — this job's failures (the closest thing the
 *                              API has to an event log)
 *   GET /domains             — per-domain policy and breaker state
 *   GET /stats               — live worker roster and queue depths
 * Seed URLs come from the local registry, because `CrawlStatusResponse`
 * does not return them. */
import { Link, useParams } from "react-router-dom";

import {
  useCancelCrawl,
  useCrawlStatus,
  useDeadLetters,
  useDomains,
  usePages,
  usePauseCrawl,
  useResumeCrawl,
  useStats,
} from "../api/hooks";
import {
  ACTIVE_STATUSES,
  CANCELLABLE_STATUSES,
  CrawlProgress,
  PAUSABLE_STATUSES,
  RESUMABLE_STATUSES,
  StatusBadge,
  activityLabel,
  errorCount,
  processedCount,
  remainingCount,
  resolveStartedAt,
} from "../components/CrawlStatus";
import {
  BackendLimitationNote,
  Badge,
  Button,
  Card,
  CardHeader,
  DetailRow,
  EmptyState,
  ErrorState,
  PageHeader,
  Skeleton,
  Spinner,
  StatCard,
} from "../components/ui/primitives";
import { useToast } from "../components/ui/Toast";
import { getRegisteredCrawl } from "../lib/crawlRegistry";
import { absoluteTime, formatDuration, formatNumber, hostOf, relativeTime } from "../lib/format";

export function CrawlDetailPage() {
  const { jobId = "" } = useParams<{ jobId: string }>();
  const status = useCrawlStatus(jobId || null);
  const pages = usePages({ jobId, limit: 25 });
  const dlq = useDeadLetters({ jobId, limit: 10 });
  const domains = useDomains();
  const stats = useStats();
  const pause = usePauseCrawl();
  const resume = useResumeCrawl();
  const cancel = useCancelCrawl();
  const toast = useToast();

  const registered = getRegisteredCrawl(jobId);
  const job = status.data;
  const started = job ? resolveStartedAt(job, registered?.createdAt) : null;

  const runTransition = (
    mutation: ReturnType<typeof usePauseCrawl>,
    pastTense: string,
    verb: string
  ) => {
    mutation.mutate(jobId, {
      onSuccess: () => toast.push({ tone: "info", title: `Crawl ${pastTense}` }),
      onError: (error: unknown) =>
        toast.push({
          tone: "error",
          title: `Could not ${verb} crawl`,
          description: (error as Error).message,
        }),
    });
  };

  if (status.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-32 w-full rounded-xl" />
        <Skeleton className="h-64 w-full rounded-xl" />
      </div>
    );
  }

  if (status.isError || !job) {
    return (
      <div className="space-y-4">
        <Link to="/crawls" className="text-sm text-slate-500 hover:underline">
          ← Back to crawls
        </Link>
        <ErrorState
          message={
            status.error
              ? (status.error as Error).message
              : "This crawl could not be loaded. It may have been removed from the database."
          }
          onRetry={() => void status.refetch()}
        />
      </div>
    );
  }

  // Domains this job actually touched, derived from its own pages.
  const jobHosts = new Set((pages.data?.items ?? []).map((page) => page.domain_id));
  const jobDomains = (domains.data ?? []).filter((domain) => jobHosts.has(domain.host));
  const isActive = ACTIVE_STATUSES.has(job.status);

  return (
    <div className="space-y-6">
      <div>
        <Link to="/crawls" className="text-sm text-slate-500 hover:underline">
          ← Back to crawls
        </Link>
        <div className="mt-2">
          <PageHeader
            title={job.name || "Untitled crawl"}
            description={activityLabel(job)}
            actions={
              <div className="flex items-center gap-2">
                {isActive && <Spinner className="h-4 w-4" />}
                <StatusBadge status={job.status} />
                {PAUSABLE_STATUSES.has(job.status) && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => runTransition(pause, "paused", "pause")}
                  >
                    Pause
                  </Button>
                )}
                {RESUMABLE_STATUSES.has(job.status) && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => runTransition(resume, "resumed", "resume")}
                  >
                    Resume
                  </Button>
                )}
                {CANCELLABLE_STATUSES.has(job.status) && (
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => runTransition(cancel, "cancelled", "cancel")}
                  >
                    Cancel
                  </Button>
                )}
              </div>
            }
          />
        </div>
      </div>

      <Card className="p-5">
        <CrawlProgress job={job} />
      </Card>

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Discovered" value={formatNumber(job.discovered)} />
        <StatCard label="Fetched" value={formatNumber(job.fetched)} tone="info" />
        <StatCard
          label="Processed"
          value={formatNumber(processedCount(job))}
          hint={`${formatNumber(job.changed)} changed · ${formatNumber(job.unchanged)} unchanged`}
        />
        <StatCard
          label="Errors"
          value={formatNumber(errorCount(job))}
          tone={errorCount(job) > 0 ? "danger" : "neutral"}
          hint={`${formatNumber(job.failed)} failed · ${formatNumber(job.dead_lettered)} dead-lettered`}
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Metadata" />
          <dl className="px-5 py-2">
            <DetailRow label="Job ID">
              <span className="font-mono text-xs">{job.id}</span>
            </DetailRow>
            <DetailRow label="Status">
              <StatusBadge status={job.status} />
            </DetailRow>
            <DetailRow label="Seed URLs">
              {registered?.seedUrls.length ? (
                <ul className="space-y-1">
                  {registered.seedUrls.map((url) => (
                    <li key={url}>
                      <a
                        href={url}
                        target="_blank"
                        rel="noreferrer"
                        className="break-all text-sky-700 hover:underline"
                      >
                        {url}
                      </a>
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="text-slate-400">
                  Not recorded in this browser — the API does not return seed URLs.
                </span>
              )}
            </DetailRow>
            <DetailRow label={started?.isLocalFallback ? "Created (local)" : "Started"}>
              {absoluteTime(started?.iso ?? null)}
              {started?.isLocalFallback && (
                <span className="ml-2 text-xs text-slate-400">
                  recorded by this browser — the API never sets started_at
                </span>
              )}
            </DetailRow>
            <DetailRow label="Finished">{absoluteTime(job.finished_at)}</DetailRow>
            <DetailRow label="Duration">
              {formatDuration(started?.iso ?? null, job.finished_at)}
            </DetailRow>
            <DetailRow label="Skipped (robots)">
              <span className="tabular-nums">{formatNumber(job.skipped_robots)}</span>
              <span className="ml-2 text-xs text-slate-400">
                URLs disallowed by robots.txt and never fetched
              </span>
            </DetailRow>
            <DetailRow label="Remaining">
              <span className="tabular-nums">{formatNumber(remainingCount(job))}</span>
              <span className="ml-2 text-xs text-slate-400">discovered but not yet fetched</span>
            </DetailRow>
          </dl>
        </Card>

        <Card>
          <CardHeader
            title="Worker activity"
            subtitle="Live cluster state — reported system-wide, not per job"
          />
          <div className="p-5">
            {stats.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : (
              <>
                <ul className="space-y-2">
                  {Object.entries(stats.data?.workers_by_role ?? {}).map(([role, count]) => (
                    <li key={role} className="flex items-center justify-between text-sm">
                      <span className="font-medium text-slate-700">{role}</span>
                      <Badge tone={count > 0 ? "success" : "neutral"} dot>
                        {count} online
                      </Badge>
                    </li>
                  ))}
                </ul>
                <ul className="mt-4 space-y-2 border-t border-slate-100 pt-4">
                  {Object.entries(stats.data?.queue_depths ?? {}).map(([queue, depth]) => (
                    <li key={queue} className="flex items-center justify-between text-sm">
                      <span className="font-mono text-xs text-slate-600">{queue}</span>
                      <Badge tone={depth > 0 ? "warning" : "neutral"}>{depth} pending</Badge>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="Domains"
          subtitle="Politeness policy and circuit-breaker state for the hosts this crawl touched"
        />
        <div className="p-5">
          {domains.isLoading || pages.isLoading ? (
            <Skeleton className="h-20 w-full" />
          ) : jobDomains.length === 0 ? (
            <p className="text-sm text-slate-500">No domain records yet for this crawl.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[520px] text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
                    <th className="pb-2 pr-4 font-medium">Host</th>
                    <th className="pb-2 pr-4 font-medium">Max RPS</th>
                    <th className="pb-2 pr-4 font-medium">Crawl delay</th>
                    <th className="pb-2 pr-4 font-medium">Breaker</th>
                    <th className="pb-2 font-medium">Blocked</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {jobDomains.map((domain) => (
                    <tr key={domain.host}>
                      <td className="py-2 pr-4 font-medium text-slate-800">{domain.host}</td>
                      <td className="py-2 pr-4 tabular-nums">{domain.max_rps ?? "—"}</td>
                      <td className="py-2 pr-4 tabular-nums">
                        {domain.crawl_delay_seconds ?? "—"}
                      </td>
                      <td className="py-2 pr-4">
                        <Badge
                          tone={domain.breaker_state === "closed" ? "success" : "danger"}
                          dot
                        >
                          {domain.breaker_state}
                        </Badge>
                      </td>
                      <td className="py-2">
                        {domain.is_blocked ? (
                          <Badge tone="danger">Blocked</Badge>
                        ) : (
                          <span className="text-slate-400">No</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Recent failures"
          subtitle="Dead-lettered tasks for this job — the closest thing the API offers to an event log"
        />
        <div className="p-5">
          {dlq.isLoading ? (
            <Skeleton className="h-20 w-full" />
          ) : (dlq.data?.items.length ?? 0) === 0 ? (
            <p className="text-sm text-slate-500">No failures recorded for this crawl.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {dlq.data?.items.map((item) => (
                <li key={item.id} className="py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Badge tone="danger">{item.error_type}</Badge>
                    <span className="text-xs text-slate-400">
                      {relativeTime(item.last_failed_at)} · {item.attempts} attempt(s)
                    </span>
                  </div>
                  {item.url && (
                    <p className="mt-1 break-all text-xs text-slate-600">{item.url}</p>
                  )}
                  <p className="mt-1 break-words text-xs text-slate-500">{item.error_message}</p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Pages"
          subtitle={`Most recent ${pages.data?.items.length ?? 0} page(s) produced by this crawl`}
        />
        <div className="p-5">
          {pages.isLoading ? (
            <Skeleton className="h-32 w-full" />
          ) : (pages.data?.items.length ?? 0) === 0 ? (
            <EmptyState
              icon="📄"
              title="No pages fetched yet"
              message="Pages appear here as workers fetch and process them."
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {pages.data?.items.map((page) => (
                <li key={page.id} className="flex items-start justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <a
                      href={page.url}
                      target="_blank"
                      rel="noreferrer"
                      className="break-all text-sm text-sky-700 hover:underline"
                    >
                      {page.url}
                    </a>
                    <p className="mt-0.5 text-xs text-slate-400">
                      {hostOf(page.url)} · depth {page.depth} · crawled{" "}
                      {relativeTime(page.last_crawled_at)}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {page.http_status !== null && page.http_status !== undefined && (
                      <Badge tone={page.http_status < 400 ? "neutral" : "danger"}>
                        {page.http_status}
                      </Badge>
                    )}
                    <Badge tone={page.state === "active" ? "success" : "neutral"}>
                      {page.state}
                    </Badge>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Card>

      <BackendLimitationNote>
        There is no per-job event/log stream endpoint, so “recent events” is represented by this
        job's dead-letter records. Worker activity is reported cluster-wide by{" "}
        <code className="rounded bg-white px-1 py-0.5 text-[11px]">GET /stats</code> and cannot be
        attributed to a single crawl.
      </BackendLimitationNote>
    </div>
  );
}
