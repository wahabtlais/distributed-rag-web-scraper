"""CLI entry point — ``python -m ragcrawl.cli <command>`` (IMPLEMENTATION_PLAN.md Task 1.5).

Plain ``argparse`` per the repository layout's "Typer/argparse" note — Typer
is not in the frozen dependency set (IMPLEMENTATION_PLAN.md §1.3) and adding
it would require an explicit amendment to ``ARCHITECTURE.md`` (Rule 3).
"""

import argparse

from ragcrawl.cli.admin import bootstrap


def main() -> None:
    parser = argparse.ArgumentParser(prog="ragcrawl", description="Operator admin commands.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "bootstrap", help="Enable required Postgres extensions and create the schema."
    )

    args = parser.parse_args()
    if args.command == "bootstrap":
        bootstrap()


if __name__ == "__main__":
    main()
