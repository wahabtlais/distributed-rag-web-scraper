# Test Scenario — copy/paste, everything below is pre-verified working

API key for all requests: `changeme-local-dev-key`
Base URL: `http://127.0.0.1:8000`

## 1. Health checks
```
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```
Expect: `{"status":"ok"}` and `{"database":true,"redis":true}`.

## 2. Ask real, cited questions (via Swagger UI or curl)
Open **http://127.0.0.1:8000/docs**, find `POST /api/v1/ask`, "Try it out", and paste each body below one at a time. (Or use curl — see note at bottom, since `/ask` streams SSE.)

**Question A (answers from the fixture site):**
```json
{"query": "What items are listed on page 1 of the listing?"}
```
Expect a real cited answer listing Item 0001–0009, citing `http://fixture-site/listing/page-1.html`.

**Question B (answers from real, crawled docs.python.org content):**
```json
{"query": "What does the pass statement do in Python?"}
```
Expect a correct explanation of `pass`, citing `https://docs.python.org/3/tutorial/controlflow.html`.

**Question C (another real-content question):**
```json
{"query": "How do you define a Python module?"}
```
Expect a correct explanation, citing `https://docs.python.org/3/tutorial/modules.html`.

**Question D (proves refusal works — out-of-corpus, should NOT hallucinate):**
```json
{"query": "What is the capital city of Brazil?"}
```
Expect: `"refused": true` and no citations — the system correctly declines instead of making something up.

## 3. Search (keyword/hybrid, non-LLM)
```
GET /api/v1/search?q=Item+0003&limit=3
GET /api/v1/search?q=module&limit=3
```

## 4. Crawl status / stats / domains / DLQ
```
GET /api/v1/stats
GET /api/v1/domains
GET /api/v1/pages?limit=10
GET /api/v1/dlq?limit=10
```

## 5. Start a brand-new real crawl (optional — takes a few minutes)
```json
POST /api/v1/crawl
{
  "name": "Wikipedia test",
  "seed_urls": ["https://en.wikipedia.org/wiki/Web_scraping"],
  "max_depth": 1,
  "max_pages": 20
}
```
Then poll `GET /api/v1/crawl/{job_id}` (id is in the response) until `fetched` stops climbing, then ask a question about web scraping.

## 6. Flower (worker/queue monitoring) — now fixed
**http://127.0.0.1:5555** — was broken (ROLE=flower crashed on startup, a real bug I found and fixed just now). Rebuilt and confirmed working — you should see 4+ workers and live queue depths.

## 7. Frontend (optional, needs Node installed)
```
cd frontend
npm install
npm run dev
```
Open http://localhost:5173 — Ask / Search / Crawls pages, backed by the same running API.

---
### Note on curl for `/ask`
`/ask` streams Server-Sent Events, not plain JSON, so a raw `curl` shows raw `event:`/`data:` lines rather than a clean answer — that's expected, not a bug. Swagger UI's "Try it out" or the frontend render it properly. If you want a one-liner:
```bash
curl -N -X POST http://127.0.0.1:8000/api/v1/ask \
  -H "X-API-Key: changeme-local-dev-key" -H "Content-Type: application/json" \
  -d '{"query": "What does the pass statement do in Python?"}'
```
