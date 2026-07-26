"""Schema validation for eval/golden_set.yaml (IMPLEMENTATION_PLAN.md Task
10.1). No real infrastructure needed — this only parses the YAML and
checks referenced paths exist as real generated fixture-site files, not
against a live indexed corpus (that's what Task 10.2's evaluation harness
itself proves, since a never-indexed expected path would simply always
score zero recall when `make eval` actually runs).
"""

from collections import Counter
from pathlib import Path

import pytest

from ragcrawl.cli.evaluate import load_golden_set
from tests.fixtures.generate_site import SITE_ROOT, generate

pytestmark = pytest.mark.unit

_GOLDEN_SET_PATH = Path(__file__).parents[3] / "eval" / "golden_set.yaml"
_EXPECTED_CATEGORY_COUNTS = {
    "single_source_factual": 12,
    "multi_source_synthesis": 8,
    "exact_identifier_lookup": 5,
    "unanswerable_refusal": 5,
}


@pytest.fixture(scope="module", autouse=True)
def _generated_site() -> None:
    generate()


def test_golden_set_has_exactly_thirty_questions() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    assert len(questions) == 30


def test_golden_set_category_distribution_matches_the_plan() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    counts = Counter(q.category for q in questions)
    assert dict(counts) == _EXPECTED_CATEGORY_COUNTS


def test_every_expected_path_exists_on_the_fixture_site() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    for question in questions:
        for source_path in question.expected_source_paths:
            file_path = SITE_ROOT / source_path.lstrip("/")
            assert file_path.is_file(), (
                f"{question.id}: expected_source_paths entry {source_path!r} "
                f"does not exist on the generated fixture site ({file_path})"
            )


def test_refusal_questions_name_no_expected_sources() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    refusals = [q for q in questions if q.category == "unanswerable_refusal"]
    assert len(refusals) == 5
    assert all(q.expected_source_paths == [] for q in refusals)


def test_non_refusal_questions_name_at_least_one_expected_source() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    for question in questions:
        if question.category != "unanswerable_refusal":
            assert question.expected_source_paths, f"{question.id} names no expected sources"


def test_multi_source_questions_name_at_least_two_expected_sources() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    for question in questions:
        if question.category == "multi_source_synthesis":
            assert len(question.expected_source_paths) >= 2, (
                f"{question.id} is multi_source_synthesis but names only "
                f"{len(question.expected_source_paths)} source(s)"
            )


def test_question_ids_are_unique() -> None:
    questions = load_golden_set(_GOLDEN_SET_PATH)
    ids = [q.id for q in questions]
    assert len(ids) == len(set(ids))
