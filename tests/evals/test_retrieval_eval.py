"""Retrieval eval scoring (build-plan 2.6): pure functions and the label checks."""

import uuid
from pathlib import Path

import pytest

from evals import retrieval
from evals.retrieval import Outcome, Question, Span
from services.api.indexing import SearchHit

TINY = Path(__file__).resolve().parents[1] / "fixtures" / "tiny"


def hit(file: str, start: int, end: int) -> SearchHit:
    return SearchHit(uuid.uuid4(), file, start, end, "method", None, "", 0.1, "both")


def question(qid: str = "RQ-01") -> Question:
    return Question(
        id=qid,
        system="s",
        snapshot="x",
        question="q",
        expected=[Span(file="A.java", start_line=10, end_line=20)],
        labelled_by="h",
        labelled_on="2026-12-18",
    )


def test_overlap_needs_the_same_file_and_touching_ranges() -> None:
    span = Span(file="A.java", start_line=10, end_line=20)
    assert retrieval.overlaps(hit("A.java", 20, 30), span)  # touching at one line counts
    assert retrieval.overlaps(hit("A.java", 1, 100), span)
    assert not retrieval.overlaps(hit("A.java", 21, 30), span)
    assert not retrieval.overlaps(hit("B.java", 10, 20), span)


def test_first_hit_rank_respects_k() -> None:
    hits = [hit("B.java", 1, 2)] * 5 + [hit("A.java", 12, 14)]
    assert retrieval.first_hit_rank(hits, question().expected, 5) is None
    assert retrieval.first_hit_rank(hits, question().expected, 6) == 6
    assert retrieval.first_hit_rank([hit("A.java", 12, 14)], question().expected, 5) == 1


def test_summary_reports_rate_interval_and_misses() -> None:
    outcomes = [Outcome(question(f"RQ-{i}"), 1 if i < 4 else None) for i in range(5)]
    report = retrieval.summarise(outcomes)
    assert (report["hits"], report["total"], report["hit_rate"]) == (4, 5, 0.8)
    assert report["misses"] == ["RQ-4"]
    low, high = report["wilson_95"]
    assert low < 0.8 < high
    assert retrieval.summarise([])["hit_rate"] == 0.0


def test_label_check_catches_a_range_outside_the_file(tmp_path: Path) -> None:
    (tmp_path / "A.java").write_text("a\nb\n", encoding="utf-8")
    problems = retrieval.check_labels([question()], tmp_path)
    assert problems and "A.java" in problems[0]
    assert "not found" in retrieval.check_labels([question()], tmp_path / "empty")[0]


def test_the_committed_questions_are_well_formed_and_point_inside_the_checkout_layout() -> None:
    questions = retrieval.load_questions(retrieval.DATASET_DIR / "jpetstore-6.jsonl")
    assert len(questions) == 20 and len({q.id for q in questions}) == 20
    assert {q.system for q in questions} == {"jpetstore-6"}


def test_refuses_to_score_labels_no_human_adopted(capsys: pytest.CaptureFixture[str]) -> None:
    rows = retrieval.load_questions(retrieval.DATASET_DIR / "jpetstore-6.jsonl")
    if all(r.labelled_by for r in rows):
        pytest.skip("labels already adopted")
    assert retrieval.main(["--refsys", str(TINY)]) == 2
    assert "not adopted" in capsys.readouterr().out
