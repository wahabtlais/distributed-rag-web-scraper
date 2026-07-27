/** Search view (Priority 6) — hybrid retrieval presented like a search
 * engine rather than raw JSON. Switching mode visibly reorders results,
 * which is the point: it makes the hybrid-vs-single-strategy difference
 * observable. */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { RETRIEVAL_MODES, useSearch, useStats, type RetrievalMode } from "../api/hooks";
import {
  BackendLimitationNote,
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Input,
  PageHeader,
  Skeleton,
  Spinner,
} from "../components/ui/primitives";
import { useToast } from "../components/ui/Toast";
import { hostOf, pathOf } from "../lib/format";

const MODE_HELP: Record<RetrievalMode, string> = {
  hybrid: "Vector + keyword, fused with Reciprocal Rank Fusion",
  semantic: "Dense vector similarity only",
  keyword: "Postgres full-text search only",
};

function ResultCard({
  result,
  rank,
}: {
  result: import("../api/client").Schemas["SearchResultItem"];
  rank: number;
}) {
  return (
    <Card className="p-4 transition-shadow hover:shadow-md">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <span className="font-medium text-emerald-700">{hostOf(result.url)}</span>
            <span className="truncate">{pathOf(result.url)}</span>
          </div>
          <a
            href={result.url}
            target="_blank"
            rel="noreferrer"
            className="mt-0.5 block truncate text-base font-medium text-sky-800 hover:underline"
          >
            {result.title ?? hostOf(result.url)}
          </a>
          {result.heading_path && (
            <p className="mt-0.5 truncate text-xs text-slate-400">{result.heading_path}</p>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <span className="text-xs tabular-nums text-slate-400">#{rank}</span>
          <Badge tone="info">{result.score.toFixed(3)}</Badge>
        </div>
      </div>

      <p className="mt-2 text-sm leading-relaxed text-slate-600">{result.snippet}</p>

      <div className="mt-3 flex items-center justify-between">
        <span className="font-mono text-[10px] text-slate-300">{result.chunk_id.slice(0, 8)}</span>
        <a href={result.url} target="_blank" rel="noreferrer">
          <Button size="sm" variant="secondary">
            Open source ↗
          </Button>
        </a>
      </div>
    </Card>
  );
}

export function SearchPage() {
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<RetrievalMode>("hybrid");
  const { data, isFetching, isError, error, refetch } = useSearch(query, mode);
  const stats = useStats(false);
  const toast = useToast();

  useEffect(() => {
    if (isError && error) {
      toast.push({
        tone: "error",
        title: "Search failed",
        description: (error as Error).message,
      });
    }
  }, [isError, error, toast]);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setQuery(input.trim());
  };

  const hasIndexedContent = (stats.data?.chunks_indexed_last_hour ?? 0) > 0 || query.length > 0;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Search"
        description="Chunk-level retrieval across every indexed page version."
      />

      <form onSubmit={handleSubmit} className="flex gap-2">
        <Input
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="Search the crawled corpus…"
          className="flex-1"
          aria-label="Search query"
        />
        <Button type="submit" disabled={!input.trim()}>
          Search
        </Button>
      </form>

      <div className="flex flex-wrap items-center gap-2">
        {RETRIEVAL_MODES.map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => setMode(option)}
            title={MODE_HELP[option]}
            className={`rounded-full px-3 py-1 text-xs font-medium capitalize transition-colors ${
              mode === option
                ? "bg-slate-900 text-white"
                : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50"
            }`}
          >
            {option}
          </button>
        ))}
        <span className="text-xs text-slate-400">{MODE_HELP[mode]}</span>
        {isFetching && <Spinner className="h-3.5 w-3.5" />}
      </div>

      {isError && (
        <ErrorState message={(error as Error).message} onRetry={() => void refetch()} />
      )}

      {isFetching && !data ? (
        <div className="space-y-3">
          <Skeleton className="h-28 w-full rounded-xl" />
          <Skeleton className="h-28 w-full rounded-xl" />
          <Skeleton className="h-28 w-full rounded-xl" />
        </div>
      ) : !query ? (
        hasIndexedContent ? (
          <EmptyState
            icon="🔍"
            title="Search the indexed corpus"
            message="Results are individual content chunks, ranked by the selected retrieval strategy."
          />
        ) : (
          <EmptyState
            icon="📥"
            title="No indexed documents available."
            message="Search needs indexed content. Start a crawl and results appear as pages are fetched and embedded."
            action={
              <Link to="/crawls">
                <Button>Create your first crawl</Button>
              </Link>
            }
          />
        )
      ) : data && data.results.length === 0 ? (
        <EmptyState
          icon="∅"
          title="No matches found"
          message={`Nothing in the index matched "${data.query}" using ${data.mode} retrieval. Try a different phrasing or switch retrieval mode.`}
        />
      ) : (
        data && (
          <>
            <p className="text-xs text-slate-500">
              {data.results.length} result{data.results.length === 1 ? "" : "s"} for{" "}
              <span className="font-medium text-slate-700">“{data.query}”</span> · {data.mode}
            </p>
            <div className="space-y-3">
              {data.results.map((result, index) => (
                <ResultCard key={result.chunk_id} result={result} rank={index + 1} />
              ))}
            </div>
          </>
        )
      )}

      <BackendLimitationNote>
        Search results do not carry an indexed-at timestamp or version number —{" "}
        <code className="rounded bg-white px-1 py-0.5 text-[11px]">SearchResultItem</code> returns
        chunk id, score, url, title, heading path and snippet only. Version metadata is available on
        the Ask page's citations, which use a richer response shape.
      </BackendLimitationNote>
    </div>
  );
}
