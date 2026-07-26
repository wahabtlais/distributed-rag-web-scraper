"""Citation marker parsing and source resolution (IMPLEMENTATION_PLAN.md
Task 6.7, ARCHITECTURE.md §13.3).

The model chooses *which* source by emitting ``[n]`` markers in its
answer; this module supplies the URL. Every field on ``Citation`` comes
from ``ContextBlock`` data already resolved from the database — the
answer text is only ever scanned for marker *numbers*, never for a URL —
so a citation's URL can never be something the model wrote or hallucinated.
"""

import re
from dataclasses import dataclass

from ragcrawl.rag.context import ContextBlock

_MARKER_RE = re.compile(r"\[(\d+)\]")
_SNIPPET_CHARS = 240


@dataclass(frozen=True)
class Citation:
    n: int
    url: str
    title: str | None
    snippet: str
    crawled_at: str
    version_no: int
    score: float


def _snippet(text: str) -> str:
    stripped = text.strip()
    if len(stripped) <= _SNIPPET_CHARS:
        return stripped
    return stripped[:_SNIPPET_CHARS].rstrip() + "…"


def resolve_citations(
    answer: str, contexts: list[ContextBlock]
) -> tuple[list[Citation], list[ContextBlock]]:
    """Returns ``(citations, also_retrieved)``. A marker naming a context
    number that doesn't exist is silently dropped, never fabricated;
    repeated markers for the same context produce one ``Citation``."""
    by_number = {block.number: block for block in contexts}
    cited_numbers: list[int] = []
    seen: set[int] = set()
    for match in _MARKER_RE.finditer(answer):
        number = int(match.group(1))
        if number in by_number and number not in seen:
            cited_numbers.append(number)
            seen.add(number)

    citations = [
        Citation(
            n=number,
            url=by_number[number].url,
            title=by_number[number].title,
            snippet=_snippet(by_number[number].text),
            crawled_at=by_number[number].crawled_at,
            version_no=by_number[number].version_no,
            score=by_number[number].score,
        )
        for number in cited_numbers
    ]
    also_retrieved = [block for block in contexts if block.number not in seen]
    return citations, also_retrieved
