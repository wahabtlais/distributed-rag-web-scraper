import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiGet, ApiError, setApiKey } from "./client";

describe("apiGet", () => {
  beforeEach(() => {
    localStorage.clear();
    setApiKey("test-key");
  });

  it("unwraps the envelope and sends the API key header", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ data: { status: "ok" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await apiGet<{ status: string }>("/health");

    expect(result).toEqual({ status: "ok" });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>)["X-API-Key"]).toBe("test-key");
  });

  it("throws ApiError with the RFC 7807 detail on a non-2xx response", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "missing or invalid X-API-Key", trace_id: "abc" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        })
      )
    );

    await expect(apiGet("/api/v1/crawl/does-not-exist")).rejects.toMatchObject({
      status: 401,
      message: "missing or invalid X-API-Key",
      traceId: "abc",
    } satisfies Partial<ApiError>);
  });
});
