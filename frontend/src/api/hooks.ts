/** TanStack Query hooks per endpoint (IMPLEMENTATION_PLAN.md Task 8.1). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiGet, apiPost, type Schemas } from "./client";

const API_V1 = "/api/v1";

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

export function useCrawlStatus(jobId: string | null) {
  return useQuery({
    queryKey: ["crawl", jobId],
    queryFn: () => apiGet<Schemas["CrawlStatusResponse"]>(`${API_V1}/crawl/${jobId}`),
    enabled: jobId !== null,
    // Crawl progress changes quickly while a job is running — short polling
    // interval trades a little request volume for progress feeling "live".
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "running" || status === "queued" ? 2000 : false;
    },
  });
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

// --- Ask -----------------------------------------------------------------

export interface AskParams {
  query: string;
  mode?: "hybrid" | "vector" | "keyword";
  domain?: string;
}

export function useAsk() {
  return useMutation({
    mutationFn: (params: AskParams) =>
      apiPost<Schemas["AskResponse"]>(`${API_V1}/ask`, { ...params, stream: false }),
  });
}

// --- Search ----------------------------------------------------------------

export function useSearch(query: string, mode: "hybrid" | "vector" | "keyword") {
  return useQuery({
    queryKey: ["search", query, mode],
    queryFn: () =>
      apiGet<Schemas["SearchResponse"]>(
        `${API_V1}/search?${new URLSearchParams({ q: query, mode })}`
      ),
    enabled: query.trim().length > 0,
  });
}
