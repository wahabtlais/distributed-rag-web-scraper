"""Anthropic provider (IMPLEMENTATION_PLAN.md Task 6.5)."""

from collections.abc import AsyncIterator

import anthropic

from ragcrawl.rag.llm.base import CompletionResult, LLMError, Message, opt_float, opt_int

_DEFAULT_MODEL = "claude-haiku-4-5-20251001"
_DEFAULT_MAX_TOKENS = 1024


def _split_system(messages: list[Message]) -> tuple[str, list[dict[str, str]]]:
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [
        {"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"
    ]
    return system, turns


class AnthropicProvider:
    def __init__(self, api_key: str, model: str = "") -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model or _DEFAULT_MODEL

    async def complete(self, messages: list[Message], **opts: object) -> CompletionResult:
        system, turns = _split_system(messages)
        try:
            response = await self._client.messages.create(
                model=self._model,
                system=system,
                messages=turns,  # type: ignore[arg-type]
                max_tokens=opt_int(opts, "max_tokens", _DEFAULT_MAX_TOKENS),
                temperature=opt_float(opts, "temperature", 0.1),
            )
        except Exception as exc:
            raise LLMError(f"Anthropic completion failed: {exc}") from exc

        text = "".join(block.text for block in response.content if block.type == "text")
        return CompletionResult(
            text=text,
            model=self._model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

    async def stream(self, messages: list[Message], **opts: object) -> AsyncIterator[str]:
        system, turns = _split_system(messages)
        try:
            async with self._client.messages.stream(
                model=self._model,
                system=system,
                messages=turns,  # type: ignore[arg-type]
                max_tokens=opt_int(opts, "max_tokens", _DEFAULT_MAX_TOKENS),
                temperature=opt_float(opts, "temperature", 0.1),
            ) as stream:
                async for chunk in stream.text_stream:
                    yield chunk
        except Exception as exc:
            raise LLMError(f"Anthropic streaming failed: {exc}") from exc
