# Compliance Documentation

Ethics and legal-compliance record for crawling targets, per
`ARCHITECTURE.md` §19 (robots.txt & Ethics Compliance) and Engineering Rules
26–30 (IMPLEMENTATION_PLAN.md §2.4).

**Status: Phase 0.** No crawling has occurred yet. The policy commitments
below are architectural and fixed; the per-domain review table and the real
skipped-URL counts are populated once crawling exists (Task 11.3) — this
document is not considered complete until they are.

## robots.txt Policy

- `robots.txt` is fetched, parsed, and honored **before every request**,
  cached 24 h per host, and evaluated against the project's declared
  User-Agent.
- `Crawl-delay`, when present, overrides the configured rate limit whenever
  it is stricter.
- `Sitemap` entries are used as an additional seed source.
- A fetch error on `robots.txt` fails **closed** (deny), not open.

## Rate Limiting & Politeness

- Default per-domain rate: **1 request/second, burst 2** — conservative,
  well below what most sites tolerate.
- Rate limiting is per-domain and **globally coordinated** (Redis Lua token
  bucket), so scaling from 2 to 20 workers never increases request rate
  against any single target.
- `Retry-After` is honored on `429`/`503`.
- A circuit breaker opens on repeated `403`s and backs off — a block is
  treated as a request to stop, not an obstacle to route around.

## Terms of Service Review

Each crawled domain's ToS is reviewed before crawling and recorded here,
matching the `domains.tos_reviewed_at` / `tos_notes` fields.

| Domain | Reviewed On | Automated Access Permitted | Rate Limits Stated | Attribution Required | Notes | Status |
|---|---|---|---|---|---|---|
| _(none yet)_ | — | — | — | — | — | Pending — no crawl target selected yet (Task 11.3) |

## Ethical Crawling Commitments

The following are architectural commitments, not aspirations — they are
enforced by design, not by operator discipline:

- No CAPTCHA solving.
- No proxy rotation.
- No TLS fingerprint spoofing or browser impersonation beyond a truthful,
  descriptive User-Agent.
- No login-wall or paywall bypass.
- No content is crawled from auth-walled or private sources.
- Conditional requests (`If-None-Match` / `If-Modified-Since`) are used to
  minimize bandwidth consumed from the target.

## Attribution

_To be completed once real crawl targets are selected (Task 11.3): any
attribution or content-reuse requirements stated in the reviewed ToS,
and how the system satisfies them (e.g. citation links back to the
source URL on every generated answer — see `ARCHITECTURE.md` §13.3)._

## Limitations & Known Gaps

- No PII detection/redaction in the processing pipeline (noted as future
  work in `ARCHITECTURE.md` §21, Governance).
- No automated takedown-request handling exists yet.
- Compliance evidence (skipped-URL counts) does not exist until a crawl has
  run — this document currently states policy only.
