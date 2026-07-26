"""Tests for ragcrawl.extract.tables (IMPLEMENTATION_PLAN.md Task 3.2)."""

import pytest

from ragcrawl.extract.tables import extract_tables

pytestmark = pytest.mark.unit


def test_simple_table_becomes_a_markdown_pipe_table() -> None:
    html = """
    <table>
      <tr><th>Name</th><th>Age</th></tr>
      <tr><td>Alice</td><td>30</td></tr>
      <tr><td>Bob</td><td>25</td></tr>
    </table>
    """
    tables = extract_tables(html)

    assert len(tables) == 1
    (parts,) = (tables[0],)
    assert len(parts) == 1
    assert "| Name | Age |" in parts[0]
    assert "| Alice | 30 |" in parts[0]
    assert "| Bob | 25 |" in parts[0]


def test_header_less_table_still_produces_a_valid_markdown_table() -> None:
    html = "<table><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>"

    parts = extract_tables(html)[0]

    assert "| a | b |" in parts[0]
    assert "| c | d |" in parts[0]
    assert "---" in parts[0]


def test_colspan_repeats_value_across_columns() -> None:
    html = """
    <table>
      <tr><th colspan="2">Merged Header</th></tr>
      <tr><td>x</td><td>y</td></tr>
    </table>
    """
    parts = extract_tables(html)[0]

    assert "| Merged Header | Merged Header |" in parts[0]


def test_rowspan_repeats_value_down_rows() -> None:
    html = """
    <table>
      <tr><th>Category</th><th>Item</th></tr>
      <tr><td rowspan="2">Fruit</td><td>Apple</td></tr>
      <tr><td>Banana</td></tr>
    </table>
    """
    parts = extract_tables(html)[0]
    body = parts[0]

    assert "| Fruit | Apple |" in body
    assert "| Fruit | Banana |" in body


def test_nested_table_is_flattened_into_the_containing_cell() -> None:
    html = """
    <table>
      <tr><th>Outer</th></tr>
      <tr><td><table><tr><td>inner</td></tr></table></td></tr>
    </table>
    """
    tables = extract_tables(html)

    # Only the outer table is extracted as its own table; the inner
    # table's text is flattened into the outer cell rather than crashing
    # or being extracted a second time as a separate top-level table.
    assert len(tables) == 1
    assert "inner" in tables[0][0]


def test_hundred_row_table_splits_with_header_repeated_in_each_part() -> None:
    rows = "".join(f"<tr><td>{i}</td><td>value-{i}</td></tr>" for i in range(100))
    html = f"<table><tr><th>Id</th><th>Value</th></tr>{rows}</table>"

    parts = extract_tables(html)[0]

    assert len(parts) == 2  # 100 data rows / 50-per-part
    assert parts[0].count("| Id | Value |") == 1
    assert parts[1].count("| Id | Value |") == 1
    assert "| 0 | value-0 |" in parts[0]
    assert "| 99 | value-99 |" in parts[1]


def test_empty_table_does_not_raise() -> None:
    assert extract_tables("<table></table>") == []


def test_malformed_table_does_not_raise() -> None:
    html = "<table><tr><td>unclosed<tr><td>row2</table>"

    parts = extract_tables(html)

    assert parts  # lxml's tolerant parsing recovers something usable
