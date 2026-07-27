/** TanStack Query hooks per endpoint (IMPLEMENTATION_PLAN.md Task 8.1).
 *
 * Every hook here maps to an endpoint that actually exists in the FastAPI
 * app. Where the UI wants something the API does not expose, that gap is
 * documented at the call site rather than mocked. */
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";

import { apiGet, apiPost, streamSse, type Schemas } from "./client";
import {
  listRegisteredCrawls,
  registerDiscoveredId,
  REGISTRY_CHANGED_EVENT,
  type RegisteredCrawl,
} from "../lib/crawlRegistry";

const API_V1 = "/api/v1";

/** The three retrieval modes the API actually accepts (`AskRequest.mode` /
 * `GET /search?mode=`). NOTE: an earlier build sent "vector", which the API
 * rejects with 422 — the correct value for dense-only retrieval is
 * "semantic". */
export const RETRIEVAL_MODES = ["hybrid", "semantic", "keyword"] as const;
export type RetrievalMode = (typeof RETRIEVAL_MODES)[number];

/** Polling cadence for live views (Priority 2). */
const LIVE_POLL_MS = 3000;

// --- Crawls ------------------------------------------------------------

export function useCreateCrawl() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["CrawlCreateRequest"]) =>
      apiPost<Schemas["CrawlCreateResponse"]>(`${API_V1}/crawl`, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["crawl"] });
    },
  });
}

function crawlRefetchInterval(status: string | undefined): number | false {
  return status === "running" || status === "queued" || status === "paused" ? LIVE_POLL_MS : false;
}

export function useCrawlStatus(jobId: string | null) {
  return useQuery({
    queryKey: ["crawl", jobId],
    queryFn: () => apiGet<Schemas["CrawlStatusResponse"]>(`${API_V1}/crawl/${jobId}`),
    enabled: jobId !== null,
    refetchInterval: (query) => crawlRefetchInterval(query.state.data?.status),
  });
}

/** Re-reads the localStorage registry whenever it changes (see
 * `lib/crawlRegistry.ts` for why a client-side registry is necessary). */
export function useCrawlRegistry(): RegisteredCrawl[] {
  const [entries, setEntries] = useState<RegisteredCrawl[]>(() => listRegisteredCrawls());
  useEffect(() => {
    const sync = () => setEntries(listRegisteredCrawls());
    window.addEventListener(REGISTRY_CHANGED_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(REGISTRY_CHANGED_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  return entries;
}

export interface CrawlListRow {
  registered: RegisteredCrawl;
  job: Schemas["CrawlStatusResponse"];
}

/**
 * Status for every crawl this browser knows about.
 *
 * The API has no `GET /crawl` list endpoint, so this fans out to the real
 * per-job status endpoint for each registered id. Ids are also back-filled
 * from `GET /pages` (which does return `job_id`), so crawls started outside
 * this browser still appear once they have produced at least one page.
 */
export function useCrawlList() {
  const registry = useCrawlRegistry();

  // Back-fill ids for jobs this browser never created.
  const pages = useQuery({
    queryKey: ["pages", "job-discovery"],
    queryFn: () => apiGet<Schemas["PageListResponse"]>(`${API_V1}/pages?limit=200`),
    refetchInterval: LIVE_POLL_MS * 4,
  });
  useEffect(() => {
    for (const page of pages.data?.items ?? []) registerDiscoveredId(page.job_id);
  }, [pages.data]);

  const results = useQueries({
    queries: registry.map((entry) => ({
      queryKey: ["crawl", entry.id],
      queryFn: () => apiGet<Schemas["CrawlStatusResponse"]>(`${API_V1}/crawl/${entry.id}`),
      refetchInterval: (query: { state: { data?: Schemas["CrawlStatusResponse"] } }) =>
        crawlRefetchInterval(query.state.data?.status),
      retry: false,
    })),
  });

  const jobs = useMemo(
    () =>
      results
        .map((result, index) => ({ registered: registry[index], job: result.data }))
        .filter((row): row is CrawlListRow => row.job !== undefined),
    [results, registry]
  );

  return {
    jobs,
    isLoading: registry.length > 0 && results.some((r) => r.isLoading),
    isDiscovering: pages.isLoading,
    /** True when a registered id no longer resolves (e.g. database reset). */
    hasStaleEntries: results.some((r) => r.isError),
  };
}

function useCrawlTransition(action: "pause" | "resume" | "cancel") {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) =>
      apiPost<Schemas["CrawlStatusResponse"]>(`${API_V1}/crawl/${jobId}/${action}`),
    onSuccess: (_data, jobId) => {
      void queryClient.invalidateQueries({ queryKey: ["crawl", jobId] });
    },
  });
}

export const usePauseCrawl = () => useCrawlTransition("pause");
export const useResumeCrawl = () => useCrawlTransition("resume");
export const useCancelCrawl = () => useCrawlTransition("cancel");

// --- Operational data ----------------------------------------------------

export function useStats(live = true) {
  return useQuery({
    queryKey: ["stats"],
    queryFn: () => apiGet<Schemas["StatsResponse"]>(`${API_V1}/stats`),
    refetchInterval: live ? LIVE_POLL_MS : false,
  });
}

export function useDomains() {
  return useQuery({
    queryKey: ["domains"],
    queryFn: () => apiGet<Schemas["DomainDetail"][]>(`${API_V1}/domains`),
  });
}

export function usePages(params: { jobId?: string; domain?: string; limit?: number } = {}) {
  const search = new URLSearchParams();
  if (params.jobId) search.set("job_id", params.jobId);
  if (params.domain) search.set("domain", params.domain);
  search.set("limit", String(params.limit ?? 50));
  const qs = search.toString();
  return useQuery({
    queryKey: ["pages", qs],
    queryFn: () => apiGet<Schemas["PageListResponse"]>(`${API_V1}/pages?${qs}`),
  });
}

export function useDeadLetters(params: { jobId?: string; limit?: number } = {}) {
  const search = new URLSearchParams();
  if (params.jobId) search.set("job_id", params.jobId);
  search.set("limit", String(params.limit ?? 20));
  const qs = search.toString();
  return useQuery({
    queryKey: ["dlq", qs],
    queryFn: () => apiGet<Schemas["DlqListResponse"]>(`${API_V1}/dlq?${qs}`),
  });
}

// --- Search ----------------------------------------------------------------

export function useSearch(query: string, mode: RetrievalMode) {
  return useQuery({
    queryKey: ["search", query, mode],
    queryFn: () =>
      apiGet<Schemas["SearchResponse"]>(
        `${API_V1}/search?${new URLSearchParams({ q: query, mode })}`
      ),
    enabled: query.trim().length > 0,
  });
}

// --- Ask -------------------------------------------------------------------

export interface AskParams {
  query: string;
  mode?: RetrievalMode;
  domain?: string;
}

/** Non-streaming ask — kept for callers that want a single JSON response
 * (`AskRequest.stream = false`). The chat view uses `useStreamingAsk`. */
export function useAsk() {
  return useMutation({
    mutationFn: (params: AskParams) =>
      apiPost<Schemas["AskResponse"]>(`${API_V1}/ask`, { ...params, stream: false }),
  });
}

export interface StreamingAskState {
  answer: string;
  citations: Schemas["CitationOut"][];
  refused: boolean;
  degraded: string[];
  traceId: string | null;
}

const EMPTY_STREAM_STATE: StreamingAskState = {
  answer: "",
  citations: [],
  refused: false,
  degraded: [],
  traceId: null,
};

/**
 * Streams `/ask` over SSE (`AskRequest.stream` defaults to true), surfacing
 * tokens as they arrive so the chat view can render them progressively.
 *
 * Event contract, as emitted by `ragcrawl/api/routers/ask.py`:
 *   `token`     -> { text }
 *   `citations` -> { citations, refused, degraded, trace_id }
 *   `done`      -> {}
 */
export function useStreamingAsk() {
  const [state, setState] = useState<StreamingAskState>(EMPTY_STREAM_STATE);
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  const reset = useCallback(() => {
    setState(EMPTY_STREAM_STATE);
    setError(null);
  }, []);

  const ask = useCallback(async (params: AskParams): Promise<StreamingAskState | null> => {
    setState(EMPTY_STREAM_STATE);
    setError(null);
    setIsStreaming(true);
    let final = EMPTY_STREAM_STATE;
    try {
      for await (const event of streamSse(`${API_V1}/ask`, { ...params, stream: true })) {
        const payload: unknown = JSON.parse(event.data);
        if (event.event === "token") {
          const text = (payload as { text?: string }).text ?? "";
          final = { ...final, answer: final.answer + text };
          setState(final);
        } else if (event.event === "citations") {
          const meta = payload as {
            citations?: Schemas["CitationOut"][];
            refused?: boolean;
            degraded?: string[];
            trace_id?: string | null;
          };
          final = {
            ...final,
            citations: meta.citations ?? [],
            refused: meta.refused ?? false,
            degraded: meta.degraded ?? [],
            traceId: meta.trace_id ?? null,
          };
          setState(final);
        }
      }
      return final;
    } catch (caught) {
      const err = caught instanceof Error ? caught : new Error(String(caught));
      setError(err);
      return null;
    } finally {
      setIsStreaming(false);
    }
  }, []);

  return { ask, reset, state, isStreaming, error };
}
