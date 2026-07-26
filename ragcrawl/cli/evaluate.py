"""Golden-set loading and retrieval evaluation — `make eval`
(IMPLEMENTATION_PLAN.md Task 10.1/10.2, ARCHITECTURE.md §13.4/§8).
"""

import asyncio
import hashlib
import json
import statistics
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ragcrawl.core.config import Settings, get_settings
from ragcrawl.core.db import build_engine, build_session_factory
from ragcrawl.core.models import EvalRun
from ragcrawl.rag.engine import ask
from ragcrawl.rag.retrieval import RetrievalMode, hybrid_search

_VALID_CATEGORIES = frozenset(
    {
        "single_source_factual",
        "multi_source_synthesis",
        "exact_identifier_lookup",
        "unanswerable_refusal",
    }
)
_REFUSAL_CATEGORY = "unanswerable_refusal"
_DEFAULT_K = 5
_DEFAULT_GOLDEN_SET_PATH = Path("eval/golden_set.yaml")
_DEFAULT_RESULTS_DIR = Path("eval/results")


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    category: str
    question: str
    expected_source_paths: list[str]
    notes: str


def load_golden_set(path: Path) -> list[GoldenQuestion]:
    """Parses and validates ``eval/golden_set.yaml``.

    Raises ``ValueError`` on any structural problem — a bad golden set
    should fail loudly at load time, not silently skew every metric
    computed from it.
    """
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "questions" not in raw:
        raise ValueError(f"{path}: missing top-level 'questions' key")

    questions: list[GoldenQuestion] = []
    seen_ids: set[str] = set()
    for i, entry in enumerate(raw["questions"]):
        missing = {"id", "category", "question", "expected_source_paths", "notes"} - entry.keys()
        if missing:
            raise ValueError(f"{path}: question #{i} missing field(s): {sorted(missing)}")

        if entry["id"] in seen_ids:
            raise ValueError(f"{path}: duplicate question id {entry['id']!r}")
        seen_ids.add(entry["id"])

        if entry["category"] not in _VALID_CATEGORIES:
            raise ValueError(
                f"{path}: question {entry['id']!r} has unknown category {entry['category']!r}"
            )

        if entry["category"] != _REFUSAL_CATEGORY and not entry["expected_source_paths"]:
            raise ValueError(
                f"{path}: question {entry['id']!r} (category {entry['category']!r}) "
                "must name at least one expected_source_paths entry"
            )
        if entry["category"] == _REFUSAL_CATEGORY and entry["expected_source_paths"]:
            raise ValueError(
                f"{path}: refusal question {entry['id']!r} must not name expected_source_paths "
                "(nothing should be citable for a genuine refusal case)"
            )

        questions.append(
            GoldenQuestion(
                id=entry["id"],
                category=entry["category"],
                question=entry["question"],
                expected_source_paths=list(entry["expected_source_paths"]),
                notes=entry["notes"],
            )
        )

    return questions


def golden_set_version(path: Path) -> str:
    """A short, stable fingerprint of the golden set's contents — cheaper
    than a hand-maintained version number, and impossible to forget to
    bump when the questions actually change."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


@dataclass(frozen=True)
class QuestionResult:
    question_id: str
    category: str
    recall: float | None  # fraction of expected_source_paths found in top-k; None for refusals
    reciprocal_rank: float | None  # 1/rank of the first correct hit, 0 if none; None for refusals
    hit: bool | None  # at least one expected path found in top-k; None for refusals
    correct_refusal: bool | None  # only set for the refusal category
    latency_ms: float


@dataclass(frozen=True)
class CategoryMetrics:
    category: str
    count: int
    recall: float | None
    mrr: float | None
    hit_rate: float | None
    refusal_accuracy: float | None
    mean_latency_ms: float


@dataclass(frozen=True)
class EvalSummary:
    golden_set_version: str
    recall_at_k: float
    mrr: float
    hit_rate: float
    refusal_accuracy: float | None
    mean_latency_ms: float
    k: int
    config: dict[str, object]
    per_category: list[CategoryMetrics]
    question_results: list[QuestionResult]


def _evaluate_retrieval_question(
    session: Session, question: GoldenQuestion, *, k: int, mode: RetrievalMode
) -> QuestionResult:
    start = time.monotonic()
    chunks = hybrid_search(session, question.question, mode=mode, k=k)
    latency_ms = (time.monotonic() - start) * 1000

    found_paths = {
        path
        for path in question.expected_source_paths
        if any(chunk.url.endswith(path) for chunk in chunks)
    }
    recall = len(found_paths) / len(question.expected_source_paths)

    first_hit_rank = next(
        (
            rank
            for rank, chunk in enumerate(chunks, start=1)
            if any(chunk.url.endswith(path) for path in question.expected_source_paths)
        ),
        None,
    )
    reciprocal_rank = 1.0 / first_hit_rank if first_hit_rank is not None else 0.0

    return QuestionResult(
        question_id=question.id,
        category=question.category,
        recall=recall,
        reciprocal_rank=reciprocal_rank,
        hit=first_hit_rank is not None,
        correct_refusal=None,
        latency_ms=latency_ms,
    )


def _evaluate_refusal_question(
    session: Session, question: GoldenQuestion, *, mode: RetrievalMode
) -> QuestionResult:
    start = time.monotonic()
    result = asyncio.run(ask(session, question.question, mode=mode))
    latency_ms = (time.monotonic() - start) * 1000
    return QuestionResult(
        question_id=question.id,
        category=question.category,
        recall=None,
        reciprocal_rank=None,
        hit=None,
        correct_refusal=result.refused,
        latency_ms=latency_ms,
    )


def evaluate_question(
    session: Session,
    question: GoldenQuestion,
    *,
    k: int = _DEFAULT_K,
    mode: RetrievalMode = "hybrid",
) -> QuestionResult:
    if question.category == _REFUSAL_CATEGORY:
        return _evaluate_refusal_question(session, question, mode=mode)
    return _evaluate_retrieval_question(session, question, k=k, mode=mode)


def _mean(values: list[float]) -> float:
    return statistics.mean(values) if values else 0.0


def _category_metrics(category: str, results: list[QuestionResult]) -> CategoryMetrics:
    if category == _REFUSAL_CATEGORY:
        correct = [1.0 if r.correct_refusal else 0.0 for r in results]
        return CategoryMetrics(
            category=category,
            count=len(results),
            recall=None,
            mrr=None,
            hit_rate=None,
            refusal_accuracy=_mean(correct),
            mean_latency_ms=_mean([r.latency_ms for r in results]),
        )
    return CategoryMetrics(
        category=category,
        count=len(results),
        recall=_mean([r.recall for r in results if r.recall is not None]),
        mrr=_mean([r.reciprocal_rank for r in results if r.reciprocal_rank is not None]),
        hit_rate=_mean([1.0 if r.hit else 0.0 for r in results if r.hit is not None]),
        refusal_accuracy=None,
        mean_latency_ms=_mean([r.latency_ms for r in results]),
    )


def summarize(
    results: list[QuestionResult], *, golden_set_ver: str, k: int, config: dict[str, object]
) -> EvalSummary:
    retrieval_results = [r for r in results if r.category != _REFUSAL_CATEGORY]
    refusal_results = [r for r in results if r.category == _REFUSAL_CATEGORY]

    per_category = [
        _category_metrics(category, [r for r in results if r.category == category])
        for category in sorted({r.category for r in results})
    ]

    return EvalSummary(
        golden_set_version=golden_set_ver,
        recall_at_k=_mean([r.recall for r in retrieval_results if r.recall is not None]),
        mrr=_mean([r.reciprocal_rank for r in retrieval_results if r.reciprocal_rank is not None]),
        hit_rate=_mean([1.0 if r.hit else 0.0 for r in retrieval_results if r.hit is not None]),
        refusal_accuracy=(
            _mean([1.0 if r.correct_refusal else 0.0 for r in refusal_results])
            if refusal_results
            else None
        ),
        mean_latency_ms=_mean([r.latency_ms for r in results]),
        k=k,
        config=config,
        per_category=per_category,
        question_results=results,
    )


def _run_config(settings: Settings, *, k: int, mode: RetrievalMode) -> dict[str, object]:
    return {
        "embedding_model": settings.embedding_model_name,
        "reranker_model": settings.reranker_model_name,
        "reranker_enabled": settings.reranker_enabled,
        "chunk_target_tokens": settings.chunk_target_tokens,
        "k": k,
        "mode": mode,
    }


def _print_summary_table(summary: EvalSummary) -> None:
    print(f"Golden set version: {summary.golden_set_version}")
    print(f"k={summary.k}  reranker_enabled={summary.config['reranker_enabled']}")
    print()
    header = (
        f"{'category':<26}{'n':>4}{'recall':>10}{'mrr':>8}{'hit_rate':>10}"
        f"{'refusal_acc':>13}{'latency_ms':>12}"
    )
    print(header)
    print("-" * len(header))
    for cat in summary.per_category:
        print(
            f"{cat.category:<26}{cat.count:>4}"
            f"{_fmt(cat.recall):>10}{_fmt(cat.mrr):>8}{_fmt(cat.hit_rate):>10}"
            f"{_fmt(cat.refusal_accuracy):>13}{cat.mean_latency_ms:>12.1f}"
        )
    print("-" * len(header))
    print(
        f"{'OVERALL':<26}{len(summary.question_results):>4}"
        f"{summary.recall_at_k:>10.3f}{summary.mrr:>8.3f}{summary.hit_rate:>10.3f}"
        f"{_fmt(summary.refusal_accuracy):>13}{summary.mean_latency_ms:>12.1f}"
    )


def _fmt(value: float | None) -> str:
    return f"{value:.3f}" if value is not None else "n/a"


def _persist_eval_run(engine: Engine, summary: EvalSummary) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    run_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            EvalRun(
                id=run_id,
                golden_set_version=summary.golden_set_version,
                recall_at_5=summary.recall_at_k,
                mrr=summary.mrr,
                hit_rate=summary.hit_rate,
                refusal_accuracy=summary.refusal_accuracy,
                mean_latency_ms=summary.mean_latency_ms,
                config=summary.config,
            )
        )
        session.commit()
    return run_id


def _write_json_artifact(summary: EvalSummary, run_id: uuid.UUID, results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    artifact_path = results_dir / f"eval_{timestamp}_{run_id.hex[:8]}.json"
    payload = {
        "run_id": str(run_id),
        "golden_set_version": summary.golden_set_version,
        "k": summary.k,
        "config": summary.config,
        "recall_at_k": summary.recall_at_k,
        "mrr": summary.mrr,
        "hit_rate": summary.hit_rate,
        "refusal_accuracy": summary.refusal_accuracy,
        "mean_latency_ms": summary.mean_latency_ms,
        "per_category": [asdict(c) for c in summary.per_category],
        "question_results": [asdict(r) for r in summary.question_results],
    }
    artifact_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return artifact_path


def run_evaluation(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    golden_set_path: Path = _DEFAULT_GOLDEN_SET_PATH,
    k: int = _DEFAULT_K,
    mode: RetrievalMode = "hybrid",
) -> EvalSummary:
    questions = load_golden_set(golden_set_path)
    with session_factory() as session:
        results = [evaluate_question(session, q, k=k, mode=mode) for q in questions]
    return summarize(
        results,
        golden_set_ver=golden_set_version(golden_set_path),
        k=k,
        config=_run_config(settings, k=k, mode=mode),
    )


def main() -> None:
    settings = get_settings()
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)

    summary = run_evaluation(session_factory, settings)
    _print_summary_table(summary)

    run_id = _persist_eval_run(engine, summary)
    artifact_path = _write_json_artifact(summary, run_id, _DEFAULT_RESULTS_DIR)
    print(f"\nPersisted eval_runs row {run_id} and {artifact_path}")


if __name__ == "__main__":
    main()
