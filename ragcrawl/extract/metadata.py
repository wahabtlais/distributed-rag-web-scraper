"""Metadata, list, and code-block extraction (IMPLEMENTATION_PLAN.md
Task 3.4, ARCHITECTURE.md §12.2).
"""

import json
from dataclasses import dataclass
from typing import Any

from langdetect import LangDetectException, detect
from selectolax.parser import HTMLParser, Node

_DEFAULT_LANGUAGE = "en"


@dataclass(frozen=True)
class ListBlock:
    ordered: bool
    items: list[str]


@dataclass(frozen=True)
class CodeBlock:
    text: str
    language: str | None


@dataclass(frozen=True)
class PageMetadata:
    open_graph: dict[str, str]
    json_ld: list[dict[str, Any]]
    meta_tags: dict[str, str]
    author: str | None
    publish_date: str | None
    canonical_url: str | None
    language: str
    lists: list[ListBlock]
    code_blocks: list[CodeBlock]


def extract_metadata(html: str, fallback_text: str = "") -> PageMetadata:
    """Everything Task 3.4 covers, all emitted together so a caller can
    drop the whole thing straight into ``page_versions.structured_data``."""
    tree = HTMLParser(html)
    open_graph = _extract_open_graph(tree)
    meta_tags = _extract_meta_tags(tree)

    return PageMetadata(
        open_graph=open_graph,
        json_ld=_extract_json_ld(tree),
        meta_tags=meta_tags,
        author=meta_tags.get("author") or open_graph.get("og:article:author"),
        publish_date=meta_tags.get("article:published_time")
        or open_graph.get("og:article:published_time"),
        canonical_url=_extract_canonical(tree),
        language=_detect_language(tree, fallback_text),
        lists=_extract_lists(tree),
        code_blocks=_extract_code_blocks(tree),
    )


def _extract_open_graph(tree: HTMLParser) -> dict[str, str]:
    result: dict[str, str] = {}
    for node in tree.css("meta[property]"):
        prop = node.attributes.get("property") or ""
        content = node.attributes.get("content")
        if prop.startswith("og:") and content:
            result[prop] = content
    return result


def _extract_json_ld(tree: HTMLParser) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text())
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, list):
            results.extend(item for item in data if isinstance(item, dict))
        elif isinstance(data, dict):
            results.append(data)
    return results


def _extract_meta_tags(tree: HTMLParser) -> dict[str, str]:
    result: dict[str, str] = {}
    for node in tree.css("meta[name]"):
        name = node.attributes.get("name") or ""
        content = node.attributes.get("content")
        if name and content:
            result[name] = content
    return result


def _extract_canonical(tree: HTMLParser) -> str | None:
    node = tree.css_first('link[rel="canonical"]')
    return node.attributes.get("href") if node is not None else None


def _detect_language(tree: HTMLParser, fallback_text: str) -> str:
    html_node = tree.css_first("html")
    declared = html_node.attributes.get("lang") if html_node is not None else None
    if declared:
        return declared.split("-")[0].lower()

    if fallback_text.strip():
        try:
            return str(detect(fallback_text))
        except LangDetectException:
            pass
    return _DEFAULT_LANGUAGE


def _extract_lists(tree: HTMLParser) -> list[ListBlock]:
    blocks: list[ListBlock] = []
    for list_node in tree.css("ul, ol"):
        if _nearest_list_ancestor(list_node) is not None:
            continue  # nested list — captured as part of its own top-level list's item text
        items = [
            child.text(deep=False, strip=True) for child in list_node.iter() if child.tag == "li"
        ]
        items = [item for item in items if item]
        if items:
            blocks.append(ListBlock(ordered=list_node.tag == "ol", items=items))
    return blocks


def _nearest_list_ancestor(node: Node) -> Node | None:
    parent = node.parent
    while parent is not None:
        if parent.tag in ("ul", "ol"):
            return parent
        parent = parent.parent
    return None


def _extract_code_blocks(tree: HTMLParser) -> list[CodeBlock]:
    blocks: list[CodeBlock] = []
    for node in tree.css("pre"):
        code_node = node.css_first("code") or node
        text = code_node.text(deep=True)  # verbatim — never stripped/re-wrapped
        language = _code_language(code_node)
        blocks.append(CodeBlock(text=text, language=language))
    return blocks


def _code_language(node: Node) -> str | None:
    class_attr = node.attributes.get("class") or ""
    for token in class_attr.split():
        if token.startswith("language-"):
            return token.removeprefix("language-")
        if token.startswith("lang-"):
            return token.removeprefix("lang-")
    return None
