"""LLM provider factory with fallback chain (IMPLEMENTATION_PLAN.md
Task 6.5): primary -> ``settings.llm_fallback_provider`` -> Ollama. Each
provider is only tried if the previous one actually raises ``LLMError``
— never an unconditional preference.
"""

from collections.abc import AsyncIterator

from ragcrawl.core.config import Settings, get_settings
from ragcrawl.rag.llm.anthropic import AnthropicProvider
from ragcrawl.rag.llm.base import CompletionResult, LLMError, LLMProvider, Message
from ragcrawl.rag.llm.ollama import OllamaProvider
from ragcrawl.rag.llm.openai import OpenAIProvider


def _build_provider(name: str, settings: Settings) -> LLMProvider:
    if name == "anthropic":
        return AnthropicProvider(settings.anthropic_api_key, settings.llm_model)
    if name == "openai":
        if settings.openrouter_api_key:
            # OpenRouter is OpenAI-API-compatible — reuses this same adapter
            # against a different, compatible host instead of introducing a
            # new provider type (docs/DECISIONS.md, 2026-07-26). Model names
            # on OpenRouter are vendor-prefixed (e.g. "openai/gpt-4o-mini"),
            # unlike direct OpenAI's bare "gpt-4o-mini".
            model = settings.llm_model or "openai/gpt-4o-mini"
            return OpenAIProvider(
                settings.openrouter_api_key, model, base_url=settings.openrouter_base_url
            )
        return OpenAIProvider(settings.openai_api_key, settings.llm_model)
    if name == "ollama":
        return OllamaProvider(settings.ollama_base_url, settings.ollama_model)
    raise ValueError(f"unknown LLM provider {name!r}")


def _fallback_chain(settings: Settings) -> list[str]:
    chain: list[str] = [settings.llm_provider]
    if settings.llm_fallback_provider not in chain:
        chain.append(settings.llm_fallback_provider)
    if "ollama" not in chain:
        chain.append("ollama")
    return chain


class FallbackLLMProvider:
    def __init__(self, settings: Settings | None = None) -> None:
        resolved = settings or get_settings()
        self._chain = [_build_provider(name, resolved) for name in _fallback_chain(resolved)]

    async def complete(self, messages: list[Message], **opts: object) -> CompletionResult:
        last_error: LLMError | None = None
        for provider in self._chain:
            try:
                return await provider.complete(messages, **opts)
            except LLMError as exc:
                last_error = exc
        raise last_error or LLMError("no LLM provider configured")

    async def stream(self, messages: list[Message], **opts: object) -> AsyncIterator[str]:
        last_error: LLMError | None = None
        for provider in self._chain:
            try:
                async for token in provider.stream(messages, **opts):
                    yield token
                return
            except LLMError as exc:
                last_error = exc
        raise last_error or LLMError("no LLM provider configured")


def build_llm_provider(settings: Settings | None = None) -> LLMProvider:
    return FallbackLLMProvider(settings)
