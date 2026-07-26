"""Tests for ragcrawl.rag.llm (IMPLEMENTATION_PLAN.md Task 6.5). The real
SDKs' HTTP transports are never touched — each provider's underlying
client method is monkeypatched directly ("mocked transports" per the plan).
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ragcrawl.core.config import Settings
from ragcrawl.rag.llm.anthropic import AnthropicProvider
from ragcrawl.rag.llm.base import CompletionResult, LLMError, LLMProvider, Message
from ragcrawl.rag.llm.factory import FallbackLLMProvider
from ragcrawl.rag.llm.ollama import OllamaProvider
from ragcrawl.rag.llm.openai import OpenAIProvider

pytestmark = pytest.mark.unit

_MESSAGES: list[Message] = [
    {"role": "system", "content": "You are helpful."},
    {"role": "user", "content": "Hello"},
]


def _anthropic_response(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=10, output_tokens=5),
    )


def _openai_shaped_response(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


def _settings(**overrides: object) -> Settings:
    return Settings(api_key="test-key", _env_file=None, **overrides)  # type: ignore[arg-type]


async def test_anthropic_provider_conforms_to_protocol() -> None:
    provider: LLMProvider = AnthropicProvider(api_key="x", model="claude-test")
    provider._client.messages.create = AsyncMock(  # type: ignore[attr-defined]
        return_value=_anthropic_response("hi there")
    )

    result = await provider.complete(_MESSAGES)

    assert result.text == "hi there"
    assert result.input_tokens == 10
    assert result.output_tokens == 5


async def test_openai_provider_conforms_to_protocol() -> None:
    provider: LLMProvider = OpenAIProvider(api_key="x", model="gpt-test")
    provider._client.chat.completions.create = AsyncMock(  # type: ignore[attr-defined]
        return_value=_openai_shaped_response("hi there")
    )

    result = await provider.complete(_MESSAGES)

    assert result.text == "hi there"
    assert result.input_tokens == 10
    assert result.output_tokens == 5


async def test_ollama_provider_conforms_to_protocol() -> None:
    provider: LLMProvider = OllamaProvider(base_url="http://localhost:11434", model="llama-test")
    provider._client.chat.completions.create = AsyncMock(  # type: ignore[attr-defined]
        return_value=_openai_shaped_response("hi there")
    )

    result = await provider.complete(_MESSAGES)

    assert result.text == "hi there"


async def test_fallback_triggers_on_primary_failure() -> None:
    settings = _settings(
        llm_provider="anthropic",
        llm_fallback_provider="openai",
        anthropic_api_key="test-anthropic-key",
        openai_api_key="test-openai-key",
    )
    fallback = FallbackLLMProvider(settings)
    primary, secondary, _tertiary = fallback._chain

    primary.complete = AsyncMock(side_effect=LLMError("primary down"))  # type: ignore[method-assign]
    secondary.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=CompletionResult(
            text="from secondary", model="m", input_tokens=None, output_tokens=None
        )
    )

    result = await fallback.complete(_MESSAGES)

    assert result.text == "from secondary"
    primary.complete.assert_awaited_once()
    secondary.complete.assert_awaited_once()


async def test_all_providers_failing_raises_llm_error() -> None:
    settings = _settings(
        llm_provider="anthropic",
        llm_fallback_provider="openai",
        anthropic_api_key="test-anthropic-key",
        openai_api_key="test-openai-key",
    )
    fallback = FallbackLLMProvider(settings)
    for provider in fallback._chain:
        provider.complete = AsyncMock(side_effect=LLMError("down"))  # type: ignore[method-assign]

    with pytest.raises(LLMError):
        await fallback.complete(_MESSAGES)
