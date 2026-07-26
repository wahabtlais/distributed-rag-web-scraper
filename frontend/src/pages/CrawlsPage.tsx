/** Crawls view (IMPLEMENTATION_PLAN.md Task 8.7) — start a crawl and watch
 * it progress live via TanStack Query polling, including the
 * skipped-by-robots count (compliance made visible). */
import { useState } from "react";

import {
  useCancelCrawl,
  useCrawlStatus,
  useCreateCrawl,
  usePauseCrawl,
  useResumeCrawl,
} from "../api/hooks";
import { Badge, Button, Card, ErrorState, Input, Spinner } from "../components/ui/primitives";

const PAUSABLE = new Set(["queued", "running"]);
const RESUMABLE = new Set(["paused"]);
const CANCELLABLE = new Set(["queued", "running", "paused"]);

function toneFor(status: string): "neutral" | "success" | "danger" | "warning" {
  if (status === "completed") return "success";
  if (status === "failed" || status === "cancelled") return "danger";
  if (status === "paused") return "warning";
  return "neutral";
}

export function CrawlsPage() {
  const [name, setName] = useState("");
  const [seedUrl, setSeedUrl] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);

  const createCrawl = useCreateCrawl();
  const status = useCrawlStatus(jobId);
  const pause = usePauseCrawl();
  const resume = useResumeCrawl();
  const cancel = useCancelCrawl();

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !seedUrl.trim()) return;
    createCrawl.mutate(
      { name, seed_urls: [seedUrl], render_policy: "auto" },
      { onSuccess: (res) => setJobId(res.job_id) }
    );
  };

  const job = status.data;

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <Card>
        <form onSubmit={handleSubmit} className="space-y-3">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Crawl name"
            className="w-full"
          />
          <Input
            value={seedUrl}
            onChange={(e) => setSeedUrl(e.target.value)}
            placeholder="Seed URL (https://…)"
            className="w-full"
          />
          <Button type="submit" disabled={createCrawl.isPending}>
            {createCrawl.isPending ? <Spinner /> : "Start crawl"}
          </Button>
        </form>
        {createCrawl.isError && (
          <div className="mt-2">
            <ErrorState message={(createCrawl.error as Error).message} />
          </div>
        )}
      </Card>

      {jobId && (
        <Card>
          {status.isLoading && <Spinner />}
          {status.isError && <ErrorState message={(status.error as Error).message} />}
          {job && (
            <>
              <div className="flex items-center justify-between">
                <span className="text-sm font-semibold">{job.name}</span>
                <Badge tone={toneFor(job.status)}>{job.status}</Badge>
              </div>
              <dl className="mt-3 grid grid-cols-3 gap-2 text-center text-sm">
                <div>
                  <dt className="text-xs text-slate-400">Discovered</dt>
                  <dd className="font-semibold">{job.discovered}</dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-400">Fetched</dt>
                  <dd className="font-semibold">{job.fetched}</dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-400">Changed</dt>
                  <dd className="font-semibold">{job.changed}</dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-400">Unchanged</dt>
                  <dd className="font-semibold">{job.unchanged}</dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-400">Skipped (robots)</dt>
                  <dd className="font-semibold">{job.skipped_robots}</dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-400">Failed</dt>
                  <dd className="font-semibold">{job.failed}</dd>
                </div>
              </dl>
              <div className="mt-4 flex gap-2">
                {PAUSABLE.has(job.status) && (
                  <Button variant="secondary" onClick={() => pause.mutate(job.id)}>
                    Pause
                  </Button>
                )}
                {RESUMABLE.has(job.status) && (
                  <Button variant="secondary" onClick={() => resume.mutate(job.id)}>
                    Resume
                  </Button>
                )}
                {CANCELLABLE.has(job.status) && (
                  <Button variant="secondary" onClick={() => cancel.mutate(job.id)}>
                    Cancel
                  </Button>
                )}
              </div>
            </>
          )}
        </Card>
      )}
    </div>
  );
}
