"""CLI entry point — ``python -m ragcrawl.cli <command>`` (IMPLEMENTATION_PLAN.md Task 1.5).

Plain ``argparse`` per the repository layout's "Typer/argparse" note — Typer
is not in the frozen dependency set (IMPLEMENTATION_PLAN.md §1.3) and adding
it would require an explicit amendment to ``ARCHITECTURE.md`` (Rule 3).
"""

import argparse

from ragcrawl.cli.admin import bootstrap, reindex
from ragcrawl.cli.benchmark import main as benchmark_main
from ragcrawl.cli.evaluate import main as evaluate_main
from ragcrawl.cli.seed import main as seed_main


def main() -> None:
    parser = argparse.ArgumentParser(prog="ragcrawl", description="Operator admin commands.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "bootstrap", help="Enable required Postgres extensions and create the schema."
    )
    reindex_parser = subparsers.add_parser(
        "reindex",
        help="Rebuild the HNSW vector index, or re-chunk/re-embed content from stored versions.",
    )
    scope = reindex_parser.add_mutually_exclusive_group()
    scope.add_argument("--job", help="Reindex only pages in this crawl job (by id).")
    scope.add_argument("--domain", help="Reindex only pages in this domain (by host).")
    scope.add_argument("--all", action="store_true", help="Reindex every page in the system.")
    reindex_parser.add_argument(
        "--force", action="store_true", help="Bypass chunk-hash reuse; re-embed every chunk."
    )
    subparsers.add_parser(
        "benchmark",
        help="Scaling benchmark harness — see `python -m ragcrawl.cli benchmark --help`.",
        add_help=False,
    )
    subparsers.add_parser(
        "evaluate",
        help="Run the golden-set retrieval evaluation (Recall@5, MRR, hit-rate, refusal accuracy).",
    )
    subparsers.add_parser(
        "seed", help="Seed the demo crawl(s) from config/sites.yaml's demo_seeds section."
    )

    args, remaining = parser.parse_known_args()
    if args.command == "bootstrap":
        bootstrap()
    elif args.command == "reindex":
        reindex(job=args.job, domain=args.domain, all_pages=args.all, force=args.force)
    elif args.command == "benchmark":
        benchmark_main(remaining)
    elif args.command == "evaluate":
        evaluate_main()
    elif args.command == "seed":
        seed_main()


if __name__ == "__main__":
    main()
