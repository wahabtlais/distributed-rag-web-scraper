/** Ask view (Priority 5) — a conversational interface over the crawled
 * corpus, streaming tokens as they arrive and rendering `[n]` markers as
 * clickable citation chips.
 *
 * Answer text is rendered as plain React text nodes only, never
 * `dangerouslySetInnerHTML` (Rule 30 — never render LLM output as raw HTML). */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { Schemas } from "../api/client";
import { RETRIEVAL_MODES, useStats, useStreamingAsk, type RetrievalMode } from "../api/hooks";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Input,
  PageHeader,
  Select,
  Spinner,
} from "../components/ui/primitives";
import { useToast } from "../components/ui/Toast";
import { hostOf, relativeTime } from "../lib/format";

const CITATION_PATTERN = /\[(\d+)\]/g;

interface Turn {
  id: number;
  question: string;
  answer: string;
  citations: Schemas["CitationOut"][];
  refused: boolean;
  degraded: string[];
  streaming: boolean;
  error: string | null;
}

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
      {parts.map((part, index) =>
        typeof part === "string" ? (
          <span key={index}>{part}</span>
        ) : (
          <button
            key={index}
            type="button"
            onClick={() => onCitationClick(part.n)}
            className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-sky-600 px-1 align-baseline text-[11px] font-semibold text-white hover:bg-sky-700"
            aria-label={`Jump to source ${part.n}`}
          >
            {part.n}
          </button>
        )
      )}
    </p>
  );
}

function CitationCard({
  citation,
  highlighted,
}: {
  citation: Schemas["CitationOut"];
  highlighted: boolean;
}) {
  return (
    <li
      id={`citation-${citation.n}`}
      className={`rounded-lg border p-3 transition-colors ${
        highlighted ? "border-sky-300 bg-sky-50" : "border-slate-200 bg-white"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <span className="mt-0.5 inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-sky-600 px-1 text-[11px] font-semibold text-white">
            {citation.n}
          </span>
          <div className="min-w-0">
            <p className="truncate text-sm font-medium text-slate-900">
              {citation.title ?? hostOf(citation.url)}
            </p>
            <p className="truncate text-xs text-slate-500">{citation.url}</p>
          </div>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <Badge tone="info">score {citation.score.toFixed(2)}</Badge>
          <Badge>v{citation.version_no}</Badge>
        </div>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-slate-600">{citation.snippet}</p>
      <div className="mt-2 flex items-center justify-between text-xs text-slate-400">
        <span>Crawled {relativeTime(citation.crawled_at)}</span>
        <a
          href={citation.url}
          target="_blank"
          rel="noreferrer"
          className="font-medium text-sky-700 hover:underline"
        >
          Open source ↗
        </a>
      </div>
    </li>
  );
}

function TurnView({ turn }: { turn: Turn }) {
  const [highlighted, setHighlighted] = useState<number | null>(null);

  const focusCitation = (n: number) => {
    setHighlighted(n);
    document
      .getElementById(`citation-${n}`)
      ?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  return (
    <div className="space-y-3">
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-slate-900 px-4 py-2.5 text-sm text-white">
          {turn.question}
        </div>
      </div>

      <div className="flex justify-start">
        <div className="w-full max-w-[95%] space-y-3">
          <Card className="rounded-2xl rounded-bl-sm p-4">
            {turn.error ? (
              <ErrorState message={turn.error} />
            ) : turn.refused ? (
              <div className="space-y-2">
                <Badge tone="warning">No confident answer in the indexed corpus</Badge>
                <p className="text-sm text-slate-600">{turn.answer}</p>
              </div>
            ) : (
              <>
                {turn.degraded.length > 0 && (
                  <div className="mb-2">
                    <Badge tone="warning">Degraded: {turn.degraded.join(", ")}</Badge>
                  </div>
                )}
                {turn.answer ? (
                  <AnswerText answer={turn.answer} onCitationClick={focusCitation} />
                ) : (
                  <div className="flex items-center gap-2 text-sm text-slate-500">
                    <Spinner className="h-3.5 w-3.5" />
                    Retrieving and generating…
                  </div>
                )}
                {turn.streaming && turn.answer && (
                  <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-slate-400 align-text-bottom" />
                )}
              </>
            )}
          </Card>

          {turn.citations.length > 0 && (
            <div>
              <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Sources ({turn.citations.length})
              </p>
              <ul className="space-y-2">
                {turn.citations.map((citation) => (
                  <CitationCard
                    key={citation.n}
                    citation={citation}
                    highlighted={highlighted === citation.n}
                  />
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function AskPage() {
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<RetrievalMode>("hybrid");
  const [turns, setTurns] = useState<Turn[]>([]);
  const { ask, state, isStreaming, error } = useStreamingAsk();
  const stats = useStats(false);
  const toast = useToast();
  const bottomRef = useRef<HTMLDivElement>(null);
  const activeTurnId = useRef<number | null>(null);

  // Mirror streaming state into the in-flight turn so tokens render live.
  useEffect(() => {
    if (activeTurnId.current === null) return;
    setTurns((current) =>
      current.map((turn) =>
        turn.id === activeTurnId.current
          ? {
              ...turn,
              answer: state.answer,
              citations: state.citations,
              refused: state.refused,
              degraded: state.degraded,
              streaming: isStreaming,
            }
          : turn
      )
    );
  }, [state, isStreaming]);

  useEffect(() => {
    if (!error || activeTurnId.current === null) return;
    const message = error.message;
    setTurns((current) =>
      current.map((turn) =>
        turn.id === activeTurnId.current ? { ...turn, error: message, streaming: false } : turn
      )
    );
    toast.push({ tone: "error", title: "Ask failed", description: message });
  }, [error, toast]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns]);

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || isStreaming) return;

    const id = Date.now();
    activeTurnId.current = id;
    setTurns((current) => [
      ...current,
      {
        id,
        question: trimmed,
        answer: "",
        citations: [],
        refused: false,
        degraded: [],
        streaming: true,
        error: null,
      },
    ]);
    setQuestion("");
    void ask({ query: trimmed, mode });
  };

  const hasIndexedContent = (stats.data?.chunks_indexed_last_hour ?? 0) > 0 || turns.length > 0;

  return (
    <div className="flex h-[calc(100vh-11rem)] flex-col space-y-4">
      <PageHeader
        title="Ask"
        description="Grounded answers over the crawled corpus, with a citation for every claim."
        actions={
          <Select
            value={mode}
            onChange={(event) => setMode(event.target.value as RetrievalMode)}
            aria-label="Retrieval mode"
          >
            {RETRIEVAL_MODES.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </Select>
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto rounded-xl bg-slate-50 p-4">
        {turns.length === 0 ? (
          hasIndexedContent ? (
            <EmptyState
              icon="💬"
              title="Ask a question about the crawled corpus"
              message="Answers cite the exact source URL and version they came from. If nothing relevant is indexed, the system refuses rather than guessing."
            />
          ) : (
            <EmptyState
              icon="📥"
              title="No documents have been indexed yet."
              message="Ask needs indexed content to answer from. Start a crawl and the corpus fills in as pages are fetched and embedded."
              action={
                <Link to="/crawls">
                  <Button>Create your first crawl</Button>
                </Link>
              }
            />
          )
        ) : (
          <div className="space-y-6">
            {turns.map((turn) => (
              <TurnView key={turn.id} turn={turn} />
            ))}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      <form onSubmit={handleSubmit} className="flex gap-2">
        <Input
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="Ask a question about the crawled corpus…"
          className="flex-1"
          disabled={isStreaming}
        />
        <Button type="submit" disabled={isStreaming || !question.trim()}>
          {isStreaming ? <Spinner className="h-3.5 w-3.5" /> : "Ask"}
        </Button>
      </form>
    </div>
  );
}
