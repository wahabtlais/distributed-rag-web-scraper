"""Ablation studies (IMPLEMENTATION_PLAN.md Task 10.3): reranker on/off,
hybrid vs. semantic-only vs. keyword-only, and chunk size 256/512/1024.

Assumes a corpus is already indexed against ``eval/golden_set.yaml``
(Task 10.2's own targeted crawl of the golden set's referenced pages —
see docs/RUNBOOK.md). Each run persists its own ``eval_runs`` row and JSON
artifact under ``eval/results/``, exactly like a normal `make eval` run —
an ablation is just several evaluation runs with one setting varied.

Usage: python scripts/run-ablations.py
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from ragcrawl.cli.admin import reindex_content  # noqa: E402
from ragcrawl.cli.evaluate import (  # noqa: E402
    EvalSummary,
    _persist_eval_run,
    _print_summary_table,
    _write_json_artifact,
    run_evaluation,
)
from ragcrawl.core.config import get_settings  # noqa: E402
from ragcrawl.core.db import build_engine, build_session_factory  # noqa: E402

_RESULTS_DIR = Path("eval/results")


def _run_and_persist(label: str, **kwargs: object) -> EvalSummary:
    settings = get_settings()
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)

    print(f"\n=== {label} ===")
    summary = run_evaluation(session_factory, settings, **kwargs)  # type: ignore[arg-type]
    _print_summary_table(summary)
    run_id = _persist_eval_run(engine, summary)
    artifact_path = _write_json_artifact(summary, run_id, _RESULTS_DIR)
    print(f"Persisted eval_runs row {run_id} and {artifact_path}")
    return summary


def _ablation_reranker() -> dict[str, EvalSummary]:
    results = {}
    for enabled in (True, False):
        os.environ["RERANKER_ENABLED"] = str(enabled)
        get_settings.cache_clear()
        label = f"reranker_enabled={enabled}"
        results[label] = _run_and_persist(label)
    os.environ.pop("RERANKER_ENABLED", None)
    get_settings.cache_clear()
    return results


def _ablation_retrieval_mode() -> dict[str, EvalSummary]:
    results = {}
    for mode in ("hybrid", "semantic", "keyword"):
        label = f"mode={mode}"
        results[label] = _run_and_persist(label, mode=mode)
    return results


def _ablation_chunk_size() -> dict[str, EvalSummary]:
    settings = get_settings()
    engine = build_engine(settings)
    results = {}
    for size in (256, 512, 1024):
        os.environ["CHUNK_TARGET_TOKENS"] = str(size)
        get_settings.cache_clear()
        print(f"\nRe-chunking/re-embedding the corpus at chunk_target_tokens={size}...")
        summary = reindex_content(engine, force=True)
        print(f"  {summary.pages} pages, {summary.embedded} chunks re-embedded")
        label = f"chunk_target_tokens={size}"
        results[label] = _run_and_persist(label)
    os.environ.pop("CHUNK_TARGET_TOKENS", None)
    get_settings.cache_clear()
    return results


def _print_deltas(title: str, results: dict[str, EvalSummary]) -> None:
    print(f"\n--- {title}: summary ---")
    print(f"{'config':<28}{'recall':>10}{'mrr':>8}{'hit_rate':>10}{'refusal_acc':>13}")
    for label, summary in results.items():
        refusal = (
            f"{summary.refusal_accuracy:.3f}" if summary.refusal_accuracy is not None else "n/a"
        )
        print(
            f"{label:<28}{summary.recall_at_k:>10.3f}{summary.mrr:>8.3f}"
            f"{summary.hit_rate:>10.3f}{refusal:>13}"
        )


def main() -> None:
    reranker_results = _ablation_reranker()
    mode_results = _ablation_retrieval_mode()
    chunk_size_results = _ablation_chunk_size()

    _print_deltas("Ablation A: reranker on/off", reranker_results)
    _print_deltas("Ablation B: retrieval mode", mode_results)
    _print_deltas("Ablation C: chunk size", chunk_size_results)


if __name__ == "__main__":
    main()
