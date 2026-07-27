/** System dashboard (Priority 7).
 *
 * Every number here comes from a real endpoint — `GET /stats`, `GET /domains`
 * and the per-job `GET /crawl/{id}` fan-out. Metrics the API does not expose
 * (corpus-wide totals for pages/chunks/embeddings) are called out as a
 * backend limitation rather than approximated. */
import { Link } from "react-router-dom";

import { useCrawlList, useDomains, useStats } from "../api/hooks";
import { ACTIVE_STATUSES, StatusBadge } from "../components/CrawlStatus";
import {
  BackendLimitationNote,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorState,
  PageHeader,
  Skeleton,
  StatCard,
} from "../components/ui/primitives";
import { formatDecimal, formatNumber, formatPercent, relativeTime } from "../lib/format";

export function DashboardPage() {
  const stats = useStats();
  const domains = useDomains();
  const { jobs, isLoading: crawlsLoading } = useCrawlList();

  const running = jobs.filter(({ job }) => ACTIVE_STATUSES.has(job.status)).length;
  const completed = jobs.filter(({ job }) => job.status === "completed").length;
  const failed = jobs.filter(({ job }) => job.status === "failed").length;
  const totalWorkers = Object.values(stats.data?.workers_by_role ?? {}).reduce((a, b) => a + b, 0);
  const recent = [...jobs].slice(0, 5);

  return (
    <div className="space-y-6">
      <PageHeader
        title="System overview"
        description="Live operational status of the distributed crawler and RAG index."
        actions={
          <Link to="/crawls">
            <Button>New crawl</Button>
          </Link>
        }
      />

      {stats.isError && <ErrorState message={(stats.error as Error).message} />}

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Sites (domains)"
          value={formatNumber(domains.data?.length)}
          hint="Distinct hosts in the frontier"
          loading={domains.isLoading}
        />
        <StatCard
          label="Running crawls"
          value={formatNumber(running)}
          tone={running > 0 ? "info" : "neutral"}
          hint="Queued or actively fetching"
          loading={crawlsLoading}
        />
        <StatCard
          label="Completed crawls"
          value={formatNumber(completed)}
          tone={completed > 0 ? "success" : "neutral"}
          loading={crawlsLoading}
        />
        <StatCard
          label="Failed crawls"
          value={formatNumber(failed)}
          tone={failed > 0 ? "danger" : "neutral"}
          loading={crawlsLoading}
        />
      </section>

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Pages / minute"
          value={formatDecimal(stats.data?.pages_per_minute)}
          hint="Throughput over the last window"
          loading={stats.isLoading}
        />
        <StatCard
          label="Error rate"
          value={formatPercent(stats.data?.error_rate)}
          tone={(stats.data?.error_rate ?? 0) > 0.05 ? "danger" : "neutral"}
          loading={stats.isLoading}
        />
        <StatCard
          label="Chunks indexed"
          value={formatNumber(stats.data?.chunks_indexed_last_hour)}
          hint="Last hour"
          loading={stats.isLoading}
        />
        <StatCard
          label="Versions created"
          value={formatNumber(stats.data?.versions_created_last_hour)}
          hint="Last hour"
          loading={stats.isLoading}
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader
            title="Workers"
            subtitle={`${totalWorkers} online across ${
              Object.keys(stats.data?.workers_by_role ?? {}).length
            } role(s)`}
          />
          <div className="p-5">
            {stats.isLoading ? (
              <div className="space-y-2">
                <Skeleton className="h-5 w-full" />
                <Skeleton className="h-5 w-2/3" />
              </div>
            ) : Object.keys(stats.data?.workers_by_role ?? {}).length === 0 ? (
              <p className="text-sm text-slate-500">No workers reporting.</p>
            ) : (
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
            )}
          </div>
        </Card>

        <Card>
          <CardHeader
            title="Queues"
            subtitle={`Dead-letter depth: ${formatNumber(stats.data?.dlq_depth)}`}
          />
          <div className="p-5">
            {stats.isLoading ? (
              <div className="space-y-2">
                <Skeleton className="h-5 w-full" />
                <Skeleton className="h-5 w-2/3" />
              </div>
            ) : Object.keys(stats.data?.queue_depths ?? {}).length === 0 ? (
              <p className="text-sm text-slate-500">No queue data reported.</p>
            ) : (
              <ul className="space-y-2">
                {Object.entries(stats.data?.queue_depths ?? {}).map(([queue, depth]) => (
                  <li key={queue} className="flex items-center justify-between text-sm">
                    <span className="font-mono text-xs text-slate-600">{queue}</span>
                    <Badge tone={depth > 0 ? "warning" : "neutral"}>{depth} pending</Badge>
                  </li>
                ))}
              </ul>
            )}
            <dl className="mt-4 grid grid-cols-2 gap-3 border-t border-slate-100 pt-4 text-sm">
              <div>
                <dt className="text-xs text-slate-500">Fetch p50</dt>
                <dd className="font-medium tabular-nums text-slate-800">
                  {stats.data?.fetch_latency_p50_ms == null
                    ? "—"
                    : `${formatDecimal(stats.data.fetch_latency_p50_ms, 0)} ms`}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Fetch p95</dt>
                <dd className="font-medium tabular-nums text-slate-800">
                  {stats.data?.fetch_latency_p95_ms == null
                    ? "—"
                    : `${formatDecimal(stats.data.fetch_latency_p95_ms, 0)} ms`}
                </dd>
              </div>
            </dl>
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="Recent crawls"
          actions={
            <Link to="/crawls">
              <Button variant="secondary" size="sm">
                View all
              </Button>
            </Link>
          }
        />
        <div className="p-5">
          {crawlsLoading ? (
            <div className="space-y-2">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : recent.length === 0 ? (
            <EmptyState
              icon="🕸"
              title="No crawls have been created."
              message="Start a crawl to populate the index and unlock Search and Ask."
              action={
                <Link to="/crawls">
                  <Button>Create your first crawl</Button>
                </Link>
              }
            />
          ) : (
            <ul className="divide-y divide-slate-100">
              {recent.map(({ job }) => (
                <li key={job.id}>
                  <Link
                    to={`/crawls/${job.id}`}
                    className="flex items-center justify-between gap-3 py-3 transition-colors hover:bg-slate-50"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-slate-900">
                        {job.name || job.id}
                      </p>
                      <p className="text-xs text-slate-500">
                        {formatNumber(job.fetched)} fetched · updated{" "}
                        {relativeTime(job.finished_at ?? job.started_at)}
                      </p>
                    </div>
                    <StatusBadge status={job.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Card>

      <BackendLimitationNote>
        Corpus-wide totals (total pages, total chunks, total embeddings) are not exposed by the API —
        <code className="mx-1 rounded bg-white px-1 py-0.5 text-[11px]">GET /stats</code>
        reports rate and last-hour counters only, and
        <code className="mx-1 rounded bg-white px-1 py-0.5 text-[11px]">GET /pages</code>
        is cursor-paginated without a total. These cards would require backend support rather than a
        client-side estimate.
      </BackendLimitationNote>
    </div>
  );
}
