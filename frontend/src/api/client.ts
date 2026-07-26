/**
 * Typed fetch wrapper (IMPLEMENTATION_PLAN.md Task 8.1). Adds the API key
 * header, unwraps the `{ data: T }` envelope every endpoint returns, and
 * normalizes RFC 7807 problem responses (ARCHITECTURE.md §14) into a single
 * `ApiError` shape the UI can render uniformly.
 */
import type { components } from "./generated";

export type Schemas = components["schemas"];

const API_KEY_STORAGE_KEY = "ragcrawl.apiKey";

export function getApiKey(): string {
  return localStorage.getItem(API_KEY_STORAGE_KEY) ?? "";
}

export function setApiKey(key: string): void {
  localStorage.setItem(API_KEY_STORAGE_KEY, key);
}

export class ApiError extends Error {
  readonly status: number;
  readonly traceId: string | null;

  constructor(status: number, detail: string, traceId: string | null) {
    super(detail);
    this.status = status;
    this.traceId = traceId;
  }
}

interface ProblemDetail {
  detail?: unknown;
  trace_id?: string | null;
}

interface Envelope<T> {
  data: T;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-API-Key": getApiKey(),
      ...init?.headers,
    },
  });

  if (!response.ok) {
    let detail = response.statusText;
    let traceId: string | null = response.headers.get("X-Trace-Id");
    try {
      const problem = (await response.json()) as ProblemDetail;
      if (typeof problem.detail === "string") {
        detail = problem.detail;
      } else if (problem.detail !== undefined) {
        detail = JSON.stringify(problem.detail);
      }
      traceId = problem.trace_id ?? traceId;
    } catch {
      // response body wasn't JSON — fall back to statusText above.
    }
    throw new ApiError(response.status, detail, traceId);
  }

  const envelope = (await response.json()) as Envelope<T>;
  return envelope.data;
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path);
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
}

export function apiPatch<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "PATCH", body: JSON.stringify(body) });
}

export interface SseEvent {
  event: string;
  data: string;
}

/** Manual SSE parsing over `fetch` — `/ask` is a POST stream, and the
 * native `EventSource` API only supports GET, so it can't be used here. */
export async function* streamSse(
  path: string,
  body: unknown,
  signal?: AbortSignal
): AsyncGenerator<SseEvent> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-API-Key": getApiKey() },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) {
    throw new ApiError(response.status, response.statusText, response.headers.get("X-Trace-Id"));
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const chunk = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const eventLine = chunk.split("\n").find((line) => line.startsWith("event: "));
      const dataLine = chunk.split("\n").find((line) => line.startsWith("data: "));
      if (eventLine && dataLine) {
        yield { event: eventLine.slice("event: ".length), data: dataLine.slice("data: ".length) };
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
}
