"""HTML table extraction to Markdown pipe tables (IMPLEMENTATION_PLAN.md
Task 3.2, ARCHITECTURE.md §12.2).

Markdown, not raw HTML or flattened prose: embedding models are trained
on Markdown, and a pipe table is the only form that keeps row/column
relationships in something the model can actually use.
"""

from bs4 import BeautifulSoup, Tag
from bs4.element import PageElement

_MAX_ROWS_PER_PART = 50


def extract_tables(html: str) -> list[list[str]]:
    """Every top-level (non-nested) ``<table>`` in ``html``, each as one
    or more Markdown pipe-table strings (split, with the header repeated,
    for tables over 50 data rows)."""
    soup = BeautifulSoup(html, "lxml")
    results: list[list[str]] = []
    for table_tag in soup.find_all("table"):
        if _nearest_table_ancestor(table_tag) is not None:
            continue  # nested inside another table — handled as that table's cell text
        try:
            grid = _extract_grid(table_tag)
        except Exception:
            continue  # malformed beyond BeautifulSoup's own tolerance — skip, don't raise
        if not grid:
            continue
        results.append(_grid_to_markdown_parts(grid))
    return results


def _nearest_table_ancestor(tag: PageElement) -> Tag | None:
    parent = tag.parent
    while parent is not None:
        if isinstance(parent, Tag) and parent.name == "table":
            return parent
        parent = parent.parent
    return None


def _extract_grid(table_tag: Tag) -> list[list[str]]:
    """Flattens colspan/rowspan into a plain rows-of-strings grid —
    spanning cells repeat their text into every row/column they cover,
    since Markdown tables have no spanning concept of their own."""
    rows_out: list[list[str]] = []
    carry: dict[int, list[int | str]] = {}  # col -> [remaining_rows, text]

    for tr in table_tag.find_all("tr"):
        if _nearest_table_ancestor(tr) is not table_tag:
            continue
        cells = [c for c in tr.find_all(["td", "th"]) if _nearest_table_ancestor(c) is table_tag]
        row: list[str] = []
        col = 0
        cell_idx = 0
        while cell_idx < len(cells) or col in carry:
            if col in carry:
                remaining, text = carry[col]
                row.append(str(text))
                if int(remaining) <= 1:
                    del carry[col]
                else:
                    carry[col][0] = int(remaining) - 1
                col += 1
                continue
            cell = cells[cell_idx]
            text = cell.get_text(" ", strip=True)
            colspan = _positive_int(cell.get("colspan"))
            rowspan = _positive_int(cell.get("rowspan"))
            for i in range(colspan):
                row.append(text)
                if rowspan > 1:
                    carry[col + i] = [rowspan - 1, text]
                col += 1
            cell_idx += 1
        if row:
            rows_out.append(row)
    return rows_out


def _positive_int(value: object) -> int:
    try:
        parsed = int(str(value)) if value else 1
    except ValueError:
        return 1
    return parsed if parsed > 0 else 1


def _grid_to_markdown_parts(grid: list[list[str]]) -> list[str]:
    width = max(len(row) for row in grid)
    normalized = [row + [""] * (width - len(row)) for row in grid]

    header, data_rows = normalized[0], normalized[1:]
    separator = ["---"] * width

    parts: list[str] = []
    if not data_rows:
        parts.append(_render_markdown_table(header, separator, []))
        return parts

    for start in range(0, len(data_rows), _MAX_ROWS_PER_PART):
        chunk = data_rows[start : start + _MAX_ROWS_PER_PART]
        parts.append(_render_markdown_table(header, separator, chunk))
    return parts


def _render_markdown_table(header: list[str], separator: list[str], rows: list[list[str]]) -> str:
    lines = [_render_row(header), _render_row(separator)]
    lines.extend(_render_row(row) for row in rows)
    return "\n".join(lines)


def _render_row(cells: list[str]) -> str:
    escaped = (cell.replace("|", "\\|") for cell in cells)
    return "| " + " | ".join(escaped) + " |"
