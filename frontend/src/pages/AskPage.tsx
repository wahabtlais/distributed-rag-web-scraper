/** Ask view (IMPLEMENTATION_PLAN.md Task 8.3) — the hero view: a question
 * box, an answer with inline `[n]` citation markers rendered as clickable
 * chips, and a panel that expands with the cited source's snippet/title/
 * date/version on click. Answer text is rendered as plain React text nodes
 * only, never `dangerouslySetInnerHTML` (Rule 30 — never render LLM output
 * as raw HTML). */
import { useState } from "react";

import type { Schemas } from "../api/client";
import { useAsk } from "../api/hooks";
import { Badge, Button, Card, ErrorState, Input, Spinner } from "../components/ui/primitives";

const CITATION_PATTERN = /\[(\d+)\]/g;

function AnswerText({
  answer,
  onCitationClick,
}: {
  answer: string;
  onCitationClick: (n: number) => void;
}) {
  const parts: (string | { n: number })[] = [];
  let lastIndex = 0;
  for (const match of answer.matchAll(CITATION_PATTERN)) {
    if (match.index === undefined) continue;
    if (match.index > lastIndex) parts.push(answer.slice(lastIndex, match.index));
    parts.push({ n: Number(match[1]) });
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < answer.length) parts.push(answer.slice(lastIndex));

  return (
    <p className="whitespace-pre-wrap text-sm leading-relaxed text-slate-800">
      {parts.map((part, i) =>
        typeof part === "string" ? (
          <span key={i}>{part}</span>
        ) : (
          <button
            key={i}
            type="button"
            onClick={() => onCitationClick(part.n)}
            className="mx-0.5 inline-flex h-5 w-5 items-center justify-center rounded-full bg-slate-900 text-xs font-semibold text-white hover:bg-slate-700"
            aria-label={`View citation ${part.n}`}
          >
            {part.n}
          </button>
        )
      )}
    </p>
  );
}

function CitationPanel({ citation }: { citation: Schemas["CitationOut"] }) {
  return (
    <Card className="mt-3">
      <div className="flex items-center justify-between">
        <span className="text-sm font-semibold">
          [{citation.n}] {citation.title ?? citation.url}
        </span>
        <Badge>v{citation.version_no}</Badge>
      </div>
      <p className="mt-2 text-sm text-slate-600">{citation.snippet}</p>
      <div className="mt-2 flex items-center justify-between text-xs text-slate-400">
        <span>Crawled {new Date(citation.crawled_at).toLocaleString()}</span>
        <a
          href={citation.url}
          target="_blank"
          rel="noreferrer"
          className="text-slate-600 underline hover:text-slate-900"
        >
          Open source
        </a>
      </div>
    </Card>
  );
}

export function AskPage() {
  const [query, setQuery] = useState("");
  const [selectedCitation, setSelectedCitation] = useState<number | null>(null);
  const ask = useAsk();

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setSelectedCitation(null);
    ask.mutate({ query });
  };

  const result = ask.data;

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <form onSubmit={handleSubmit} className="flex gap-2">
        <Input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Ask a question about the crawled corpus…"
          className="flex-1"
        />
        <Button type="submit" disabled={ask.isPending}>
          {ask.isPending ? <Spinner /> : "Ask"}
        </Button>
      </form>

      {ask.isError && <ErrorState message={(ask.error as Error).message} />}

      {result && (
        <Card>
          {result.refused ? (
            <Badge tone="warning">No confident answer found in the corpus</Badge>
          ) : (
            <>
              {result.degraded.length > 0 && (
                <div className="mb-2">
                  <Badge tone="warning">Degraded: {result.degraded.join(", ")}</Badge>
                </div>
              )}
              <AnswerText answer={result.answer} onCitationClick={setSelectedCitation} />
            </>
          )}

          {selectedCitation !== null &&
            result.citations.find((c) => c.n === selectedCitation) && (
              <CitationPanel citation={result.citations.find((c) => c.n === selectedCitation)!} />
            )}
        </Card>
      )}
    </div>
  );
}
