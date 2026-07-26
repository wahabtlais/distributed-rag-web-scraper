/** Search view (IMPLEMENTATION_PLAN.md Task 8.4) — hybrid retrieval made
 * visible: switching mode visibly reorders results. */
import { useState } from "react";

import { useSearch } from "../api/hooks";
import { Badge, Card, EmptyState, ErrorState, Input, Spinner } from "../components/ui/primitives";

const MODES = ["hybrid", "vector", "keyword"] as const;
type Mode = (typeof MODES)[number];

export function SearchPage() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<Mode>("hybrid");
  const { data, isFetching, isError, error } = useSearch(query, mode);

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <Input
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Search the crawled corpus…"
        className="w-full"
      />

      <div className="flex gap-2">
        {MODES.map((m) => (
          <button
            key={m}
            type="button"
            onClick={() => setMode(m)}
            className={`rounded-full px-3 py-1 text-xs font-medium ${
              mode === m ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600"
            }`}
          >
            {m}
          </button>
        ))}
        {isFetching && <Spinner />}
      </div>

      {isError && <ErrorState message={(error as Error).message} />}

      {data && (
        <p className="text-xs text-slate-400">
          {data.results.length} result{data.results.length === 1 ? "" : "s"}
        </p>
      )}

      {data && data.results.length === 0 && <EmptyState message="No matches found." />}

      <div className="space-y-3">
        {data?.results.map((r) => (
          <Card key={r.chunk_id}>
            <div className="flex items-center justify-between">
              <span className="text-sm font-semibold">{r.title ?? r.url}</span>
              <Badge>{r.score.toFixed(3)}</Badge>
            </div>
            {r.heading_path && <p className="text-xs text-slate-400">{r.heading_path}</p>}
            <p className="mt-1 text-sm text-slate-600">{r.snippet}</p>
          </Card>
        ))}
      </div>
    </div>
  );
}
