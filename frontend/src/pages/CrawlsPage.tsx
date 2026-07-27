/** Crawl management dashboard (Priorities 1, 2, 4).
 *
 * Lists every crawl this browser knows about with live-polled status,
 * progress and counters, and offers the real lifecycle controls the API
 * exposes (pause / resume / cancel). Completed crawls stay visible;
 * running ones are visually highlighted. */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import type { Schemas } from "../api/client";
import {
  useCancelCrawl,
  useCrawlList,
  useCreateCrawl,
  usePauseCrawl,
  useResumeCrawl,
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
  resolveStartedAt,
} from "../components/CrawlStatus";
import {
  BackendLimitationNote,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorState,
  Input,
  PageHeader,
  Skeleton,
  Spinner,
} from "../components/ui/primitives";
import { useToast } from "../components/ui/Toast";
import { formatDuration, formatNumber, relativeTime } from "../lib/format";
import { registerCrawl } from "../lib/crawlRegistry";

type Filter = "all" | "active" | "finished";

function NewCrawlForm() {
  const [name, setName] = useState("");
  const [seedUrl, setSeedUrl] = useState("");
  const [maxDepth, setMaxDepth] = useState("1");
  const [maxPages, setMaxPages] = useState("25");
  const createCrawl = useCreateCrawl();
  const toast = useToast();

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const trimmedName = name.trim();
    const trimmedUrl = seedUrl.trim();
    if (!trimmedName || !trimmedUrl) return;

    createCrawl.mutate(
      {
        name: trimmedName,
        seed_urls: [trimmedUrl],
        render_policy: "auto",
        max_depth: Number(maxDepth) || 0,
        max_pages: Number(maxPages) || 25,
      },
      {
        onSuccess: (response) => {
          registerCrawl({
            id: response.job_id,
            name: trimmedName,
            seedUrls: [trimmedUrl],
            createdAt: new Date().toISOString(),
          });
          toast.push({
            tone: "success",
            title: "Crawl started",
            description: `"${trimmedName}" is queued for admission.`,
          });
          setName("");
          setSeedUrl("");
        },
        onError: (error) => {
          toast.push({
            tone: "error",
            title: "Could not start crawl",
            description: (error as Error).message,
          });
        },
      }
    );
  };

  return (
    <Card>
      <CardHeader
        title="Start a new crawl"
        subtitle="Seeds pass through robots.txt, rate limiting and the circuit breaker before any fetch."
      />
      <form onSubmit={handleSubmit} className="space-y-3 p-5">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Name</span>
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Python docs"
              className="w-full"
              required
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Seed URL</span>
            <Input
              value={seedUrl}
              onChange={(event) => setSeedUrl(event.target.value)}
              placeholder="https://example.com/docs"
              type="url"
              className="w-full"
              required
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Max depth</span>
            <Input
              value={maxDepth}
              onChange={(event) => setMaxDepth(event.target.value)}
              type="number"
              min={0}
              max={10}
              className="w-full"
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-slate-600">Max pages</span>
            <Input
              value={maxPages}
              onChange={(event) => setMaxPages(event.target.value)}
              type="number"
              min={1}
              className="w-full"
            />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={createCrawl.isPending}>
            {createCrawl.isPending && <Spinner className="h-3.5 w-3.5" />}
            {createCrawl.isPending ? "Starting…" : "Start crawl"}
          </Button>
          <p className="max-w-md text-xs text-slate-500">
            Deep crawls of large sites discover far more URLs than a polite per-domain rate limit can
            drain — keep depth low for a quick demo.
          </p>
        </div>
        {createCrawl.isError && <ErrorState message={(createCrawl.error as Error).message} />}
      </form>
    </Card>
  );
}

function CrawlRow({
  job,
  seedUrls,
  createdAt,
}: {
  job: Schemas["CrawlStatusResponse"];
  seedUrls: string[];
  createdAt: string;
}) {
  const pause = usePauseCrawl();
  const resume = useResumeCrawl();
  const cancel = useCancelCrawl();
  const toast = useToast();
  const isActive = ACTIVE_STATUSES.has(job.status);
  const errors = errorCount(job);
  const started = resolveStartedAt(job, createdAt);

  const runTransition = (
    mutation: ReturnType<typeof usePauseCrawl>,
    pastTense: string,
    verb: string
  ) => {
    mutation.mutate(job.id, {
      onSuccess: () => toast.push({ tone: "info", title: `Crawl ${pastTense}` }),
      onError: (error: unknown) =>
        toast.push({
          tone: "error",
          title: `Could not ${verb} crawl`,
          description: (error as Error).message,
        }),
    });
  };

  const metrics = [
    { label: "Discovered", value: job.discovered },
    { label: "Fetched", value: job.fetched },
    { label: "Processed", value: processedCount(job) },
    { label: "Changed", value: job.changed },
    { label: "Skipped (robots)", value: job.skipped_robots },
    { label: "Errors", value: errors },
  ];

  return (
    <Card
      className={`overflow-hidden transition-shadow hover:shadow-md ${
        isActive ? "ring-1 ring-sky-200" : ""
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-4">
        <div className="min-w-0">
          <Link
            to={`/crawls/${job.id}`}
            className="truncate text-sm font-semibold text-slate-900 hover:underline"
          >
            {job.name || job.id}
          </Link>
          <p className="mt-0.5 truncate text-xs text-slate-500">
            {seedUrls[0] ?? "Seed URL not recorded in this browser"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {isActive && <Spinner className="h-3.5 w-3.5" />}
          <StatusBadge status={job.status} />
        </div>
      </div>

      <div className="px-5 py-3">
        <CrawlProgress job={job} />
        <p className="mt-2 text-xs text-slate-500">{activityLabel(job)}</p>
      </div>

      <dl className="grid grid-cols-3 gap-px border-t border-slate-100 bg-slate-100 text-center sm:grid-cols-6">
        {metrics.map((metric) => (
          <div key={metric.label} className="bg-white px-2 py-3">
            <dt className="text-[10px] uppercase tracking-wide text-slate-400">{metric.label}</dt>
            <dd
              className={`text-sm font-semibold tabular-nums ${
                metric.label === "Errors" && metric.value > 0 ? "text-red-600" : "text-slate-900"
              }`}
            >
              {formatNumber(metric.value)}
            </dd>
          </div>
        ))}
      </dl>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-5 py-3">
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
          <span title={started.isLocalFallback ? "Recorded locally — the API never sets started_at" : undefined}>
            {started.isLocalFallback ? "Created" : "Started"} {relativeTime(started.iso)}
          </span>
          <span>
            Duration{" "}
            <span className="tabular-nums">{formatDuration(started.iso, job.finished_at)}</span>
          </span>
          {job.finished_at && <span>Finished {relativeTime(job.finished_at)}</span>}
        </div>
        <div className="flex gap-2">
          {PAUSABLE_STATUSES.has(job.status) && (
            <Button size="sm" variant="secondary" onClick={() => runTransition(pause, "paused", "pause")}>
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
          <Link to={`/crawls/${job.id}`}>
            <Button size="sm" variant="ghost">
              Details →
            </Button>
          </Link>
        </div>
      </div>
    </Card>
  );
}

export function CrawlsPage() {
  const { jobs, isLoading } = useCrawlList();
  const [filter, setFilter] = useState<Filter>("all");

  const isFinished = (status: string) => !ACTIVE_STATUSES.has(status) && status !== "paused";

  const visible = useMemo(() => {
    if (filter === "active") return jobs.filter(({ job }) => ACTIVE_STATUSES.has(job.status));
    if (filter === "finished") return jobs.filter(({ job }) => isFinished(job.status));
    return jobs;
  }, [jobs, filter]);

  const counts = useMemo(
    () => ({
      all: jobs.length,
      active: jobs.filter(({ job }) => ACTIVE_STATUSES.has(job.status)).length,
      finished: jobs.filter(({ job }) => isFinished(job.status)).length,
    }),
    [jobs]
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Crawls"
        description="Live status of every crawl job, refreshed automatically every few seconds."
      />

      <NewCrawlForm />

      <div className="flex flex-wrap items-center gap-2">
        {(["all", "active", "finished"] as const).map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => setFilter(option)}
            className={`rounded-full px-3 py-1 text-xs font-medium capitalize transition-colors ${
              filter === option
                ? "bg-slate-900 text-white"
                : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50"
            }`}
          >
            {option} ({counts[option]})
          </button>
        ))}
      </div>

      {isLoading && jobs.length === 0 ? (
        <div className="space-y-3">
          <Skeleton className="h-40 w-full rounded-xl" />
          <Skeleton className="h-40 w-full rounded-xl" />
        </div>
      ) : jobs.length === 0 ? (
        <EmptyState
          icon="🕸"
          title="No crawls have been created."
          message="Start one above to populate the index — Search and Ask stay empty until a crawl has indexed content."
        />
      ) : visible.length === 0 ? (
        <EmptyState
          icon="⧗"
          title={`No ${filter} crawls`}
          message="Try a different filter to see the rest."
        />
      ) : (
        <div className="space-y-3">
          {visible.map(({ job, registered }) => (
            <CrawlRow
              key={job.id}
              job={job}
              seedUrls={registered.seedUrls}
              createdAt={registered.createdAt}
            />
          ))}
        </div>
      )}

      <BackendLimitationNote>
        The API exposes{" "}
        <code className="rounded bg-white px-1 py-0.5 text-[11px]">GET /crawl/&#123;id&#125;</code> but
        no list endpoint, so this page tracks job ids locally and back-fills them from{" "}
        <code className="rounded bg-white px-1 py-0.5 text-[11px]">GET /pages</code>. Crawls started
        elsewhere appear once they have produced at least one page.
      </BackendLimitationNote>
    </div>
  );
}
