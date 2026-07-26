"""Boilerplate removal with a three-tier fallback chain (IMPLEMENTATION_PLAN.md
Task 3.1, ARCHITECTURE.md §12.1).

Tier 1 (`trafilatura`) handles the overwhelming majority of real pages
correctly; tiers 2/3 exist for the pages it gives up on (SPA shells,
unusual markup) rather than returning empty content.
"""

from dataclasses import dataclass
from enum import StrEnum

import trafilatura
from selectolax.parser import HTMLParser, Node

_MIN_CHARS = 200
_ALWAYS_STRIPPED = ("script", "style", "svg", "noscript", "template")
_CHROME_TAGS = ("nav", "header", "footer", "aside", "form", *_ALWAYS_STRIPPED)


class ExtractionStrategy(StrEnum):
    TRAFILATURA = "trafilatura"
    STRUCTURAL = "structural"
    BODY_MINUS_CHROME = "body_minus_chrome"


@dataclass(frozen=True)
class HeadingNode:
    level: int
    text: str


@dataclass(frozen=True)
class BoilerplateResult:
    text: str
    headings: list[HeadingNode]
    strategy: ExtractionStrategy


def extract_main_content(html: str) -> BoilerplateResult:
    """Main-content text plus an ordered heading tree, via whichever tier
    of the fallback chain actually produced usable content."""
    headings = _extract_headings(html)

    primary = _try_trafilatura(html)
    if primary is not None and len(primary) >= _MIN_CHARS:
        return BoilerplateResult(primary, headings, ExtractionStrategy.TRAFILATURA)

    structural = _try_structural(html)
    if structural is not None and len(structural) >= _MIN_CHARS:
        return BoilerplateResult(structural, headings, ExtractionStrategy.STRUCTURAL)

    return BoilerplateResult(
        _body_minus_chrome(html), headings, ExtractionStrategy.BODY_MINUS_CHROME
    )


def _try_trafilatura(html: str) -> str | None:
    return trafilatura.extract(
        html,
        include_comments=False,
        include_tables=False,
        favor_precision=True,
    )


def _try_structural(html: str) -> str | None:
    tree = HTMLParser(html)
    for tag in _ALWAYS_STRIPPED:
        for node in tree.css(tag):
            node.decompose()

    for selector in ("main", "article"):
        candidate = tree.css_first(selector)
        if candidate is not None:
            text = candidate.text(separator=" ", strip=True)
            if text:
                return text

    return _highest_density_block(tree)


def _highest_density_block(tree: HTMLParser) -> str | None:
    """The `div`/`section` with the most direct text content — a cheap,
    dependency-free proxy for "text density" good enough for the second
    fallback tier (the third tier is the true last resort)."""
    best_text = ""
    for node in tree.css("div, section"):
        text = node.text(separator=" ", strip=True)
        if len(text) > len(best_text):
            best_text = text
    return best_text or None


def _body_minus_chrome(html: str) -> str:
    tree = HTMLParser(html)
    for tag in _CHROME_TAGS:
        for node in tree.css(tag):
            node.decompose()

    body = tree.css_first("body")
    if body is None:
        return tree.text(separator=" ", strip=True)
    return body.text(separator=" ", strip=True)


def _extract_headings(html: str) -> list[HeadingNode]:
    tree = HTMLParser(html)
    headings: list[HeadingNode] = []
    for node in tree.css("h1, h2, h3, h4, h5, h6"):
        text = node.text(strip=True)
        if text:
            headings.append(HeadingNode(level=_heading_level(node), text=text))
    return headings


def _heading_level(node: Node) -> int:
    return int(node.tag[1])
