"""Coverage from the tool call log (spec section 10, FR-9, BR-IN-04)."""

from services.api.agents.coverage import compute_coverage, coverage_statement

SCOPE = {"A.java": 100, "B.sql": 50}


def r(file: str, start: int, end: int) -> dict[str, object]:
    return {"file": file, "start_line": start, "end_line": end}


def test_overlapping_and_repeated_ranges_count_each_line_once() -> None:
    cov = compute_coverage(SCOPE, [r("A.java", 1, 40), r("A.java", 30, 60), r("A.java", 1, 40)])
    assert (cov.lines_seen, cov.lines_in_scope, cov.files_touched, cov.files_in_scope) == (
        60,
        150,
        1,
        2,
    )
    assert cov.pct == 40.0


def test_ranges_are_clipped_to_the_file_and_foreign_or_malformed_ranges_are_ignored() -> None:
    cov = compute_coverage(
        SCOPE,
        [
            r("A.java", 90, 500),  # clipped to 100
            r("Other.java", 1, 10),  # not in scope
            r("B.sql", 0, 5),  # clipped to 1..5
            {"file": "B.sql", "start_line": "x", "end_line": 3},
            {"file": 7, "start_line": 1, "end_line": 3},
            r("B.sql", 20, 10),  # empty
        ],
    )
    assert cov.lines_seen == 11 + 5 and cov.files_touched == 2


def test_no_scope_means_no_percentage() -> None:
    cov = compute_coverage({}, [r("A.java", 1, 5)])
    assert cov.pct is None
    assert "no coverage can be stated" in coverage_statement(cov)


def test_nothing_seen_is_zero_not_none() -> None:
    cov = compute_coverage(SCOPE, [])
    assert cov.pct == 0.0 and "0 of 150 lines" in coverage_statement(cov)


def test_the_statement_says_seen_not_understood() -> None:
    text = coverage_statement(compute_coverage({"A.java": 2000}, [r("A.java", 1, 500)]))
    assert "500 of 2,000 lines" in text and "(25.0%)" in text
    assert "seen, not what was understood" in text
