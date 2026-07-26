"""``LLMProvider`` Protocol and shared types (IMPLEMENTATION_PLAN.md Task 6.5)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict


class Message(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class CompletionResult:
    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None


class LLMError(Exception):
    """Uniform error for any provider failure — the engine handles exactly
    this one type, never a provider-specific SDK exception."""


class LLMProvider(Protocol):
    async def complete(self, messages: list[Message], **opts: object) -> CompletionResult: ...

    def stream(self, messages: list[Message], **opts: object) -> AsyncIterator[str]: ...


def opt_int(opts: dict[str, object], key: str, default: int) -> int:
    value = opts.get(key, default)
    return value if isinstance(value, int) else default


def opt_float(opts: dict[str, object], key: str, default: float) -> float:
    value = opts.get(key, default)
    return value if isinstance(value, (int, float)) else default
