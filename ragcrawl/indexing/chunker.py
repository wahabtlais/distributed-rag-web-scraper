"""Structure-aware, token-bounded chunker (IMPLEMENTATION_PLAN.md Task 5.1,
ARCHITECTURE.md §13.1).

Splits on structure first — paragraphs within a heading section — never
character-bounded, always by ``tiktoken`` token count. Tables and code
blocks are never split further (Task 3.2's own >50-row table splitting
already makes each table *part* atomic on its own); a heading path is
prepended to every chunk's embedded text.
"""

import re
from dataclasses import dataclass

import tiktoken

from ragcrawl.core.config import get_settings
from ragcrawl.core.enums import ChunkContentType

_ENCODING = tiktoken.get_encoding("cl100k_base")
# Not independently configurable: no Settings field exists for it, and
# nothing has ever needed one — small windows always get folded into a
# neighbour regardless of the target/max token settings above it.
_MIN_TOKENS = 100

_PARAGRAPH_RE = re.compile(r"\n\s*\n")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    content_type: ChunkContentType
    text: str  # what actually gets embedded — heading path + overlap + own content
    heading_path: str | None
    char_start: int
    char_end: int
    token_count: int


def token_count(text: str) -> int:
    return len(_ENCODING.encode(text))


def _with_heading(text: str, heading_path: str | None) -> str:
    return f"{heading_path}\n\n{text}" if heading_path else text


def chunk_prose(
    clean_text: str,
    heading_path: str | None = None,
    *,
    target_tokens: int | None = None,
    max_tokens: int | None = None,
    overlap_tokens: int | None = None,
) -> list[Chunk]:
    """Paragraph-packed, token-bounded, sentence-aligned-overlap chunks
    of ``clean_text``. ``char_start``/``char_end`` index into
    ``clean_text`` itself and always round-trip exactly.

    Each of ``target_tokens``/``max_tokens``/``overlap_tokens`` defaults to
    its matching ``Settings.chunk_*`` field — pass one explicitly to
    override without touching global settings (the evaluation harness's
    chunk-size ablation, Task 10.3, does exactly this for ``target_tokens``
    rather than mutating env vars per run).
    """
    settings = get_settings()
    target = target_tokens if target_tokens is not None else settings.chunk_target_tokens
    max_t = max_tokens if max_tokens is not None else settings.chunk_max_tokens
    overlap_budget = overlap_tokens if overlap_tokens is not None else settings.chunk_overlap_tokens

    paragraphs = _split_paragraphs(clean_text)
    if not paragraphs:
        return []

    windows = _pack_paragraphs(paragraphs, target_tokens=target, max_tokens=max_t)
    windows = _merge_small_windows(windows)

    chunks: list[Chunk] = []
    previous_own_text = ""
    for own_text, start, end in windows:
        overlap = (
            _last_sentences_within_budget(previous_own_text, overlap_budget)
            if previous_own_text
            else ""
        )
        full_text = f"{overlap}\n\n{own_text}" if overlap else own_text
        embed_text = _with_heading(full_text, heading_path)
        chunks.append(
            Chunk(
                content_type=ChunkContentType.PROSE,
                text=embed_text,
                heading_path=heading_path,
                char_start=start,
                char_end=end,
                token_count=token_count(embed_text),
            )
        )
        previous_own_text = own_text
    return chunks


def chunk_table(markdown_parts: list[str], heading_path: str | None = None) -> list[Chunk]:
    """One atomic chunk per table part — never split further, even if it
    exceeds the token ceiling (an atomic unit always wins over the token
    bound, per Task 5.1's acceptance criteria)."""
    chunks = []
    pos = 0
    for part in markdown_parts:
        embed_text = _with_heading(part, heading_path)
        chunks.append(
            Chunk(
                content_type=ChunkContentType.TABLE,
                text=embed_text,
                heading_path=heading_path,
                char_start=pos,
                char_end=pos + len(part),
                token_count=token_count(embed_text),
            )
        )
        pos += len(part)
    return chunks


def chunk_code_block(text: str, heading_path: str | None = None) -> Chunk:
    """Always atomic — a code block is never re-wrapped or split."""
    embed_text = _with_heading(text, heading_path)
    return Chunk(
        content_type=ChunkContentType.CODE,
        text=embed_text,
        heading_path=heading_path,
        char_start=0,
        char_end=len(text),
        token_count=token_count(embed_text),
    )


def chunk_list(items: list[str], heading_path: str | None = None) -> Chunk:
    """Always atomic — list items stay whole and in order."""
    text = "\n".join(f"- {item}" for item in items)
    embed_text = _with_heading(text, heading_path)
    return Chunk(
        content_type=ChunkContentType.LIST,
        text=embed_text,
        heading_path=heading_path,
        char_start=0,
        char_end=len(text),
        token_count=token_count(embed_text),
    )


def _split_paragraphs(text: str) -> list[tuple[str, int, int]]:
    """``(paragraph_text, start, end)`` for each non-blank paragraph,
    with ``start``/``end`` indexing into ``text`` itself."""
    paragraphs: list[tuple[str, int, int]] = []
    pos = 0
    for part in _PARAGRAPH_RE.split(text):
        start = text.index(part, pos) if part else pos
        end = start + len(part)
        if part.strip():
            paragraphs.append((part, start, end))
        pos = end
    return paragraphs


def _pack_paragraphs(
    paragraphs: list[tuple[str, int, int]], *, target_tokens: int, max_tokens: int
) -> list[tuple[str, int, int]]:
    windows: list[tuple[str, int, int]] = []
    current_parts: list[str] = []
    current_start = paragraphs[0][1]
    current_end = current_start

    for text, start, end in paragraphs:
        candidate = [*current_parts, text]
        if current_parts and token_count("\n\n".join(candidate)) > target_tokens:
            windows.append(("\n\n".join(current_parts), current_start, current_end))
            current_parts = []
            current_start = start
        current_parts.append(text)
        current_end = end
    if current_parts:
        windows.append(("\n\n".join(current_parts), current_start, current_end))

    return [
        w
        for window in windows
        for w in _split_if_oversized(window, target_tokens=target_tokens, max_tokens=max_tokens)
    ]


def _split_if_oversized(
    window: tuple[str, int, int], *, target_tokens: int, max_tokens: int
) -> list[tuple[str, int, int]]:
    """A single paragraph that alone exceeds the hard max still can't be
    character-split — split on sentence boundaries instead, the same
    structural principle one level down."""
    text, start, _end = window
    if token_count(text) <= max_tokens:
        return [window]

    sentences = _SENTENCE_RE.split(text)
    sub_windows: list[tuple[str, int, int]] = []
    cursor = start
    current = ""
    current_start = start
    for sentence in sentences:
        candidate = f"{current} {sentence}".strip() if current else sentence
        if current and token_count(candidate) > target_tokens:
            sub_windows.append((current, current_start, cursor))
            current = sentence
            current_start = cursor
        else:
            current = candidate
        cursor += len(sentence) + 1
    if current:
        sub_windows.append((current, current_start, start + len(text)))
    return sub_windows


def _merge_small_windows(
    windows: list[tuple[str, int, int]],
) -> list[tuple[str, int, int]]:
    if len(windows) <= 1:
        return windows

    merged = [windows[0]]
    for text, start, end in windows[1:]:
        if token_count(text) < _MIN_TOKENS:
            prev_text, prev_start, _ = merged[-1]
            merged[-1] = (f"{prev_text}\n\n{text}", prev_start, end)
        else:
            merged.append((text, start, end))

    if len(merged) > 1 and token_count(merged[0][0]) < _MIN_TOKENS:
        first_text, first_start, _ = merged[0]
        second_text, _, second_end = merged[1]
        merged[1] = (f"{first_text}\n\n{second_text}", first_start, second_end)
        merged.pop(0)

    return merged


def _last_sentences_within_budget(text: str, budget_tokens: int) -> str:
    """The longest suffix of ``text``, aligned to sentence boundaries,
    that fits within ``budget_tokens``."""
    sentences = _SENTENCE_RE.split(text)
    suffix = ""
    for sentence in reversed(sentences):
        candidate = f"{sentence} {suffix}".strip() if suffix else sentence
        if token_count(candidate) > budget_tokens:
            break
        suffix = candidate
    return suffix
