"""Integration tests for the evaluation harness (IMPLEMENTATION_PLAN.md
Task 10.2) — metrics computed correctly on a synthetic set with known
answers.

``test_summarize_...`` proves the aggregation arithmetic (recall/MRR/
hit-rate/refusal-accuracy, per-category breakdown) directly against
hand-constructed ``QuestionResult``s with known values — the fastest,
most deterministic way to verify "metrics computed correctly," decoupled
from retrieval quality itself (already covered by
``tests/integration/rag/test_retrieval.py``). The remaining tests prove
the *wiring* between a real (small, fake-embedded) corpus and those same
metrics, end to end.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine

import ragcrawl.cli.evaluate as evaluate_module
import ragcrawl.indexing.diffing as diffing_module
from ragcrawl.cli.evaluate import (
    GoldenQuestion,
    QuestionResult,
    evaluate_question,
    summarize,
)
from ragcrawl.core.db import build_session_factory
from ragcrawl.core.enums import PageState
from ragcrawl.core.models import CrawlJob, Domain, Page, PageVersion
from ragcrawl.extract.schema import ExtractedPage
from ragcrawl.indexing.pipeline import index_page_version
from ragcrawl.rag.engine import AskResult

pytestmark = pytest.mark.integration

_EMPTY_STRUCTURED_DATA = {
    "headings": [],
    "tables": [],
    "lists": [],
    "code_blocks": [],
    "metadata": {},
    "links": [],
    "publish_date": None,
}


@pytest.fixture(autouse=True)
def _fake_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_embed_passages(texts: list[str]) -> list[list[float]]:
        return [[float(len(text) % 97)] + [0.0] * 383 for text in texts]

    monkeypatch.setattr(diffing_module, "embed_passages", fake_embed_passages)


def _seed_indexed_page(engine: Engine, url: str, clean_text: str) -> uuid.UUID:
    session_factory = build_session_factory(engine)
    job_id = uuid.uuid4()
    host = f"example-{uuid.uuid4().hex[:8]}.test"
    page_id = uuid.uuid4()
    with session_factory() as session:
        session.add(CrawlJob(id=job_id, name="evaluate test", seed_urls=[url]))
        session.add(Domain(host=host))
        session.commit()
    with session_factory() as session:
        session.add(
            Page(
                id=page_id,
                job_id=job_id,
                domain_id=host,
                url=url,
                canonical_url=url,
                url_hash=uuid.uuid4().hex,
                state=PageState.ACTIVE,
            )
        )
        session.commit()
    with session_factory() as session:
        session.add(
            PageVersion(
                id=uuid.uuid4(),
                page_id=page_id,
                version_no=1,
                raw_hash="raw1",
                clean_hash="clean1",
                clean_text=clean_text,
                word_count=len(clean_text.split()),
                language="en",
                structured_data=_EMPTY_STRUCTURED_DATA,
                is_active=True,
            )
        )
        session.flush()
        version = session.execute(
            select(PageVersion).where(PageVersion.page_id == page_id)
        ).scalar_one()
        page = session.get(Page, page_id)
        assert page is not None
        page.current_version_id = version.id
        session.commit()
    with session_factory() as session:
        extracted = ExtractedPage(
            url=url, clean_text=clean_text, language="en", word_count=len(clean_text.split())
        )
        index_page_version(session, page_id, extracted)
        session.commit()
    return page_id


def test_summarize_computes_metrics_correctly_on_known_results() -> None:
    results = [
        # single_source_factual: a perfect top-1 hit.
        QuestionResult(
            question_id="sf-1",
            category="single_source_factual",
            recall=1.0,
            reciprocal_rank=1.0,
            hit=True,
            correct_refusal=None,
            latency_ms=10.0,
        ),
        # single_source_factual: a complete miss.
        QuestionResult(
            question_id="sf-2",
            category="single_source_factual",
            recall=0.0,
            reciprocal_rank=0.0,
            hit=False,
            correct_refusal=None,
            latency_ms=20.0,
        ),
        # multi_source_synthesis: found 1 of 2 expected sources, at rank 2.
        QuestionResult(
            question_id="ms-1",
            category="multi_source_synthesis",
            recall=0.5,
            reciprocal_rank=0.5,
            hit=True,
            correct_refusal=None,
            latency_ms=30.0,
        ),
        # unanswerable_refusal: correctly refused.
        QuestionResult(
            question_id="rf-1",
            category="unanswerable_refusal",
            recall=None,
            reciprocal_rank=None,
            hit=None,
            correct_refusal=True,
            latency_ms=40.0,
        ),
        # unanswerable_refusal: incorrectly answered instead of refusing.
        QuestionResult(
            question_id="rf-2",
            category="unanswerable_refusal",
            recall=None,
            reciprocal_rank=None,
            hit=None,
            correct_refusal=False,
            latency_ms=50.0,
        ),
    ]

    summary = summarize(results, golden_set_ver="test-v1", k=5, config={"k": 5})

    # Overall, across the 3 retrieval questions (sf-1, sf-2, ms-1):
    assert summary.recall_at_k == pytest.approx((1.0 + 0.0 + 0.5) / 3)
    assert summary.mrr == pytest.approx((1.0 + 0.0 + 0.5) / 3)
    assert summary.hit_rate == pytest.approx(2 / 3)  # sf-1 and ms-1 hit, sf-2 missed
    # Across the 2 refusal questions (rf-1, rf-2):
    assert summary.refusal_accuracy == pytest.approx(0.5)
    assert summary.mean_latency_ms == pytest.approx((10 + 20 + 30 + 40 + 50) / 5)
    assert summary.golden_set_version == "test-v1"

    by_category = {c.category: c for c in summary.per_category}
    assert by_category["single_source_factual"].recall == pytest.approx(0.5)
    assert by_category["single_source_factual"].hit_rate == pytest.approx(0.5)
    assert by_category["multi_source_synthesis"].recall == pytest.approx(0.5)
    assert by_category["unanswerable_refusal"].refusal_accuracy == pytest.approx(0.5)
    assert by_category["unanswerable_refusal"].recall is None


def test_summarize_with_no_refusal_questions_reports_none() -> None:
    results = [
        QuestionResult(
            question_id="sf-1",
            category="single_source_factual",
            recall=1.0,
            reciprocal_rank=1.0,
            hit=True,
            correct_refusal=None,
            latency_ms=10.0,
        )
    ]
    summary = summarize(results, golden_set_ver="test-v1", k=5, config={})
    assert summary.refusal_accuracy is None


def test_evaluate_question_finds_the_expected_page_at_rank_one(engine: Engine) -> None:
    url = "https://x/needle-page"
    _seed_indexed_page(
        engine, url, "This page discusses the unique keyword ZANZIBARFLUX extensively. " * 5
    )
    question = GoldenQuestion(
        id="q-1",
        category="single_source_factual",
        question="ZANZIBARFLUX",
        expected_source_paths=["/needle-page"],
        notes="synthetic",
    )

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        result = evaluate_question(session, question, k=5)

    assert result.recall == pytest.approx(1.0)
    assert result.hit is True
    assert result.reciprocal_rank == pytest.approx(1.0)


def test_evaluate_question_scores_zero_when_expected_page_was_never_indexed(
    engine: Engine,
) -> None:
    _seed_indexed_page(engine, "https://x/unrelated-page", "Completely unrelated content here.")
    question = GoldenQuestion(
        id="q-2",
        category="single_source_factual",
        question="something",
        expected_source_paths=["/page-that-does-not-exist-anywhere"],
        notes="synthetic",
    )

    session_factory = build_session_factory(engine)
    with session_factory() as session:
        result = evaluate_question(session, question, k=5)

    assert result.recall == pytest.approx(0.0)
    assert result.hit is False
    assert result.reciprocal_rank == pytest.approx(0.0)


def test_evaluate_question_uses_ask_for_refusal_category(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_result = AskResult(
        answer="refused",
        citations=[],
        also_retrieved=[],
        refused=True,
        degraded=[],
        trace_id="trace-1",
    )

    async def _ask_stub(session: object, query: str, **kwargs: object) -> AskResult:
        return fake_result

    monkeypatch.setattr(evaluate_module, "ask", _ask_stub)

    question = GoldenQuestion(
        id="rf-1",
        category="unanswerable_refusal",
        question="what is the meaning of life",
        expected_source_paths=[],
        notes="synthetic",
    )
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        result = evaluate_question(session, question, k=5)

    assert result.correct_refusal is True
    assert result.recall is None
    assert result.hit is None
