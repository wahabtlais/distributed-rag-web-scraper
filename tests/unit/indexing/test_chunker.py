"""Tests for ragcrawl.indexing.chunker (IMPLEMENTATION_PLAN.md Task 5.1)."""

import pytest

from ragcrawl.core.enums import ChunkContentType
from ragcrawl.indexing.chunker import (
    _MIN_TOKENS,
    chunk_code_block,
    chunk_list,
    chunk_prose,
    chunk_table,
    token_count,
)

pytestmark = pytest.mark.unit

# chunk_prose()'s target_tokens/max_tokens/overlap_tokens each default to
# their matching Settings.chunk_* field (Task 10.3 made target_tokens
# configurable, e.g. for the chunk-size ablation) — tests pass them
# explicitly so expected values are self-contained rather than depending
# on whatever the live Settings defaults happen to be.
_TARGET_TOKENS = 512
_MAX_TOKENS = 768


def _paragraph(n_words: int, marker: str = "word") -> str:
    return " ".join(f"{marker}{i}" for i in range(n_words))


def test_no_chunk_exceeds_the_hard_max() -> None:
    text = "\n\n".join(_paragraph(150) for _ in range(20))

    chunks = chunk_prose(text, target_tokens=_TARGET_TOKENS, max_tokens=_MAX_TOKENS)

    assert all(c.token_count <= _MAX_TOKENS for c in chunks)


def test_a_single_oversized_paragraph_is_still_split_on_sentence_boundaries() -> None:
    huge_paragraph = " ".join(
        f"This is sentence number {i} in one giant paragraph." for i in range(400)
    )

    chunks = chunk_prose(huge_paragraph, target_tokens=_TARGET_TOKENS, max_tokens=_MAX_TOKENS)

    assert all(c.token_count <= _MAX_TOKENS for c in chunks)
    assert len(chunks) > 1


def test_overlap_is_present_between_consecutive_chunks() -> None:
    # Real sentences (period-terminated) — sentence-aligned overlap has
    # no boundary to align to over a bag of bare words with no punctuation.
    paragraph = " ".join(f"This is sentence number {i} in the paragraph." for i in range(30))
    text = "\n\n".join(f"{paragraph} (block {i})" for i in range(10))

    chunks = chunk_prose(text)

    assert len(chunks) >= 2
    last_sentence_of_first_chunk = chunks[0].text.strip().split(". ")[-1]
    assert last_sentence_of_first_chunk[:20] in chunks[1].text


def test_overlap_tokens_override_of_zero_disables_overlap() -> None:
    # Same class of gap as target_tokens: Settings.chunk_overlap_tokens
    # existed but the chunker used a hardcoded 75 regardless.
    paragraph = " ".join(f"This is sentence number {i} in the paragraph." for i in range(30))
    text = "\n\n".join(f"{paragraph} (block {i})" for i in range(10))

    chunks = chunk_prose(text, overlap_tokens=0)

    assert len(chunks) >= 2
    last_sentence_of_first_chunk = chunks[0].text.strip().split(". ")[-1]
    assert last_sentence_of_first_chunk[:20] not in chunks[1].text


def test_small_trailing_chunk_is_merged_with_a_neighbour() -> None:
    text = "\n\n".join([_paragraph(150) for _ in range(3)] + ["tiny trailing paragraph"])

    chunks = chunk_prose(text)

    assert all(c.token_count >= _MIN_TOKENS for c in chunks)


def test_target_tokens_override_produces_smaller_chunks_than_the_default() -> None:
    # Task 10.3's chunk-size ablation needs this to actually work — a real,
    # previously-undiscovered gap: Settings.chunk_target_tokens existed but
    # the chunker ignored it entirely, always splitting at a hardcoded 512.
    # Small paragraphs (~60 tokens each) that pack several-to-a-window at
    # the default target (512) but fewer-to-a-window at a smaller one —
    # unlike test_no_chunk_exceeds_the_hard_max's large paragraphs, which
    # already sit at one-per-window regardless of target and wouldn't
    # show a difference here.
    text = "\n\n".join(_paragraph(30) for _ in range(20))

    default_chunks = chunk_prose(text, target_tokens=_TARGET_TOKENS, max_tokens=_MAX_TOKENS)
    small_chunks = chunk_prose(text, target_tokens=200, max_tokens=300)

    assert all(c.token_count <= 300 for c in small_chunks)
    assert len(small_chunks) > len(default_chunks)


def test_heading_path_is_prepended_to_chunk_text() -> None:
    text = _paragraph(50)

    chunks = chunk_prose(text, heading_path="Guide > Install > Docker")

    assert chunks[0].text.startswith("Guide > Install > Docker")
    assert chunks[0].heading_path == "Guide > Install > Docker"


def test_char_offsets_round_trip_exactly() -> None:
    text = "\n\n".join(_paragraph(20, marker=f"p{i}w") for i in range(5))

    chunks = chunk_prose(text)

    for chunk in chunks:
        # The offsets index into the *original* text, not the embedded
        # (heading + overlap prefixed) chunk.text.
        span = text[chunk.char_start : chunk.char_end]
        assert span.strip() != ""
        assert span in text


def test_empty_text_produces_no_chunks() -> None:
    assert chunk_prose("") == []
    assert chunk_prose("   \n\n   ") == []


def test_table_parts_become_atomic_chunks_never_split() -> None:
    huge_table_part = "| a | b |\n" + ("| " + "x" * 2000 + " | y |\n")

    chunks = chunk_table([huge_table_part, "| c | d |\n"])

    assert len(chunks) == 2
    assert all(c.content_type == ChunkContentType.TABLE for c in chunks)
    assert huge_table_part in chunks[0].text


def test_code_block_is_never_re_wrapped() -> None:
    code = "def f():\n    return 1\n"

    chunk = chunk_code_block(code, heading_path="API Reference")

    assert chunk.content_type == ChunkContentType.CODE
    assert code in chunk.text
    assert chunk.text.startswith("API Reference")


def test_list_items_stay_whole_and_ordered() -> None:
    chunk = chunk_list(["first", "second", "third"])

    assert chunk.content_type == ChunkContentType.LIST
    assert "- first" in chunk.text
    assert chunk.text.index("first") < chunk.text.index("second") < chunk.text.index("third")


def test_token_count_is_deterministic() -> None:
    assert token_count("hello world") == token_count("hello world")
