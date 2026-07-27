/**
 * Client-side registry of crawl jobs this browser knows about.
 *
 * WHY THIS EXISTS — a real backend limitation, not a design preference:
 * the API exposes `GET /api/v1/crawl/{job_id}` but has **no list endpoint**
 * (`GET /api/v1/crawl`). There is therefore no server-side way to enumerate
 * crawls. Rather than invent an endpoint or fabricate data, the UI keeps its
 * own registry of job ids and polls each one's real status individually.
 *
 * It also records the two fields `CrawlStatusResponse` does not return but
 * the user did supply at creation time (`seed_urls`, and the client-side
 * creation timestamp), so the details view can show them truthfully.
 *
 * Consequence, surfaced in the UI rather than hidden: crawls started from a
 * different browser, an incognito window, or curl will not appear until
 * their ids are discovered via `GET /api/v1/pages` (which does return
 * `job_id` per page) — see `useDiscoveredJobIds`.
 */

const STORAGE_KEY = "ragcrawl.crawlRegistry.v1";

export interface RegisteredCrawl {
  id: string;
  /** Mirrors what the user typed; the status endpoint also returns a name. */
  name: string;
  seedUrls: string[];
  /** Client clock — the API's `started_at` stays null until work begins. */
  createdAt: string;
}

function readRaw(): RegisteredCrawl[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (entry): entry is RegisteredCrawl =>
        typeof entry === "object" &&
        entry !== null &&
        typeof (entry as RegisteredCrawl).id === "string"
    );
  } catch {
    return [];
  }
}

/** Newest first. */
export function listRegisteredCrawls(): RegisteredCrawl[] {
  return readRaw().sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1));
}

export function getRegisteredCrawl(id: string): RegisteredCrawl | undefined {
  return readRaw().find((entry) => entry.id === id);
}

export function registerCrawl(entry: RegisteredCrawl): void {
  const existing = readRaw().filter((candidate) => candidate.id !== entry.id);
  localStorage.setItem(STORAGE_KEY, JSON.stringify([entry, ...existing]));
  window.dispatchEvent(new Event(REGISTRY_CHANGED_EVENT));
}

/** Adds an id discovered from the API (e.g. via `/pages`) with no local
 * metadata, so it still shows up in the list and gets polled for real. */
export function registerDiscoveredId(id: string): void {
  if (readRaw().some((entry) => entry.id === id)) return;
  registerCrawl({ id, name: "", seedUrls: [], createdAt: new Date(0).toISOString() });
}

export function forgetCrawl(id: string): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(readRaw().filter((e) => e.id !== id)));
  window.dispatchEvent(new Event(REGISTRY_CHANGED_EVENT));
}

/** Lets components re-read the registry when another component writes it. */
export const REGISTRY_CHANGED_EVENT = "ragcrawl:registry-changed";
