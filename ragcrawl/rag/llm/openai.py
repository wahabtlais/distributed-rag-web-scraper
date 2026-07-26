"""OpenAI provider (IMPLEMENTATION_PLAN.md Task 6.5)."""

from collections.abc import AsyncIterator

import openai

from ragcrawl.rag.llm.base import CompletionResult, LLMError, Message, opt_float

_DEFAULT_MODEL = "gpt-4o-mini"


class OpenAIProvider:
    def __init__(self, api_key: str, model: str = "", *, base_url: str | None = None) -> None:
        self._client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)
        self._model = model or _DEFAULT_MODEL

    async def complete(self, messages: list[Message], **opts: object) -> CompletionResult:
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": m["role"], "content": m["content"]} for m in messages],  # type: ignore[misc]
                temperature=opt_float(opts, "temperature", 0.1),
            )
        except Exception as exc:
            raise LLMError(f"OpenAI completion failed: {exc}") from exc

        choice = response.choices[0]
        usage = response.usage
        return CompletionResult(
            text=choice.message.content or "",
            model=self._model,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )

    async def stream(self, messages: list[Message], **opts: object) -> AsyncIterator[str]:
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": m["role"], "content": m["content"]} for m in messages],  # type: ignore[misc]
                temperature=opt_float(opts, "temperature", 0.1),
                stream=True,
            )
            async for chunk in response:  # type: ignore[union-attr]
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        except Exception as exc:
            raise LLMError(f"OpenAI streaming failed: {exc}") from exc
