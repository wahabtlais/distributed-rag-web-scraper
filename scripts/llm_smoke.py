"""LLM provider connectivity smoke test (IMPLEMENTATION_PLAN.md Task 1.9).

Retires ARCHITECTURE.md §22 risk #4 (LLM provider availability, Medium/High):
sends a minimal prompt to every provider named in the adapter Protocol
(§7.12) — Anthropic, OpenAI, Ollama — before Phase 6's RAG engine depends on
any of them, and reports clearly which ones actually respond.

Standalone diagnostic, run directly on the host (not through Docker):

    python scripts/llm_smoke.py

If Ollama runs locally rather than in a container, override OLLAMA_BASE_URL
in your `.env` — the default, `http://ollama:11434`, assumes an in-Compose
hostname; docker-compose.yml does not (yet) define an `ollama` service, so
that hostname only resolves once you're pointed at wherever Ollama actually
runs (e.g. `http://localhost:11434` for a host-installed Ollama).
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass

import httpx

from ragcrawl.core.config import get_settings

PROMPT = "Reply with exactly one word: OK"
RESPONSE_TOKEN_CAP = 8

# ARCHITECTURE.md §7.12 names these as the default small/fast models.
# They are not Settings fields — Settings has one generic `llm_model` for
# whichever provider ends up primary — because this script deliberately
# checks all three providers regardless of which one is currently primary.
ANTHROPIC_SMOKE_MODEL = "claude-haiku-4-5-20251001"
OPENAI_SMOKE_MODEL = "gpt-4o-mini"


@dataclass
class ProviderResult:
    provider: str
    model: str
    available: bool
    latency_ms: float | None = None
    response: str | None = None
    error: str | None = None


def check_anthropic(api_key: str) -> ProviderResult:
    if not api_key:
        return ProviderResult(
            "anthropic", ANTHROPIC_SMOKE_MODEL, available=False, error="ANTHROPIC_API_KEY not set"
        )

    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    start = time.perf_counter()
    try:
        message = client.messages.create(
            model=ANTHROPIC_SMOKE_MODEL,
            max_tokens=RESPONSE_TOKEN_CAP,
            messages=[{"role": "user", "content": PROMPT}],
        )
    except Exception as exc:  # noqa: BLE001 - report any failure, this is a diagnostic
        return ProviderResult("anthropic", ANTHROPIC_SMOKE_MODEL, False, error=str(exc))

    latency_ms = (time.perf_counter() - start) * 1000
    text = "".join(block.text for block in message.content if block.type == "text")
    return ProviderResult("anthropic", ANTHROPIC_SMOKE_MODEL, True, latency_ms, text.strip())


def check_openai(api_key: str) -> ProviderResult:
    if not api_key:
        return ProviderResult(
            "openai", OPENAI_SMOKE_MODEL, available=False, error="OPENAI_API_KEY not set"
        )

    import openai

    client = openai.OpenAI(api_key=api_key)
    start = time.perf_counter()
    try:
        completion = client.chat.completions.create(
            model=OPENAI_SMOKE_MODEL,
            max_tokens=RESPONSE_TOKEN_CAP,
            messages=[{"role": "user", "content": PROMPT}],
        )
    except Exception as exc:  # noqa: BLE001 - report any failure, this is a diagnostic
        return ProviderResult("openai", OPENAI_SMOKE_MODEL, False, error=str(exc))

    latency_ms = (time.perf_counter() - start) * 1000
    text = completion.choices[0].message.content or ""
    return ProviderResult("openai", OPENAI_SMOKE_MODEL, True, latency_ms, text.strip())


def check_ollama(base_url: str, model: str) -> ProviderResult:
    start = time.perf_counter()
    try:
        response = httpx.post(
            f"{base_url.rstrip('/')}/api/generate",
            json={"model": model, "prompt": PROMPT, "stream": False},
            timeout=30.0,
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - report any failure, this is a diagnostic
        return ProviderResult("ollama", model, False, error=str(exc))

    latency_ms = (time.perf_counter() - start) * 1000
    text = response.json().get("response", "")
    return ProviderResult("ollama", model, True, latency_ms, text.strip())


def report(result: ProviderResult) -> None:
    if result.available:
        print(
            f"[ OK ] {result.provider:<10} model={result.model:<30} "
            f"latency={result.latency_ms:.0f}ms response={result.response!r}",
            flush=True,
        )
    else:
        print(
            f"[FAIL] {result.provider:<10} model={result.model:<30} error={result.error}",
            flush=True,
        )


def main() -> int:
    settings = get_settings()

    results = [
        check_anthropic(settings.anthropic_api_key),
        check_openai(settings.openai_api_key),
        check_ollama(settings.ollama_base_url, settings.ollama_model),
    ]

    print("LLM provider connectivity report", flush=True)
    print("=" * 72, flush=True)
    for result in results:
        report(result)
    print("=" * 72, flush=True)

    available = [r for r in results if r.available]
    if not available:
        print("FAIL: no LLM provider is reachable.", file=sys.stderr)
        return 1

    if len(available) < len(results):
        print(
            f"DEGRADED: only {len(available)}/{len(results)} providers reachable — "
            "see docs/DECISIONS.md for the recorded risk.",
            file=sys.stderr,
        )
    else:
        print("OK: all configured providers reachable.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
