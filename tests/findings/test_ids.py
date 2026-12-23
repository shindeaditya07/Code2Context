"""Match-then-mint IDs (spec section 11, FR-8, BR-OUT-02)."""

import json
from pathlib import Path
from typing import Any

import pytest

from services.api.findings import ids
from services.api.findings.evidence import hash_range
from services.api.findings.ids import Assignment, StoredFinding, assign_id
from services.api.models.findings import Agent, Evidence

TEXT = "".join(f"line {n}\n" for n in range(1, 41))


def ref(start: int, end: int, file: str = "A.java", text: str = TEXT) -> Evidence:
    return Evidence(
        file=file, start_line=start, end_line=end, content_hash=hash_range(text, start, end)
    )


def stored(
    finding_id: str, claim: str, *evidence: Evidence, agent: Agent = "business_rules"
) -> StoredFinding:
    return StoredFinding(finding_id, agent, claim, tuple(evidence))


# ---- evidence overlap -------------------------------------------------------------------


def test_identical_ranges_score_one() -> None:
    assert ids.evidence_overlap([ref(1, 3), ref(10, 12)], [ref(10, 12), ref(1, 3)]) == 1.0


def test_overlapping_ranges_with_the_same_hash_match() -> None:
    # Same text elsewhere in a file is not enough, but overlap plus identical hash is.
    same = ref(5, 6)
    assert ids.evidence_overlap([same], [same]) == 1.0


def test_overlap_without_identical_hash_does_not_match() -> None:
    assert ids.evidence_overlap([ref(1, 5)], [ref(3, 7)]) == 0.0


def test_changed_content_with_the_same_lines_does_not_match() -> None:
    changed = TEXT.replace("line 2\n", "edited\n")
    assert ids.evidence_overlap([ref(1, 3)], [ref(1, 3, text=changed)]) == 0.0


def test_the_same_hash_in_another_file_does_not_match() -> None:
    assert ids.evidence_overlap([ref(1, 3)], [ref(1, 3, file="B.java")]) == 0.0


def test_the_same_hash_in_a_disjoint_range_does_not_match() -> None:
    text = "same\nsame\nsame\nsame\n"
    assert ids.evidence_overlap([ref(1, 1, text=text)], [ref(3, 3, text=text)]) == 0.0


def test_a_stored_range_matches_at_most_one_new_range() -> None:
    one = ref(1, 3)
    assert ids.evidence_overlap([one, one], [one]) == 0.5


def test_score_uses_the_larger_range_count() -> None:
    a, b, c, d, e = (ref(n, n) for n in (1, 3, 5, 7, 9))
    assert ids.evidence_overlap([a, b, c, d], [a, b, c, d, e]) == 0.8
    assert ids.evidence_overlap([a, b, c], [a, b, c, d, e]) == 0.6
    assert ids.evidence_overlap([a], [a, b]) == 0.5


def test_no_evidence_never_matches() -> None:
    assert ids.evidence_overlap([], []) == 0.0
    assert ids.evidence_overlap([ref(1, 1)], []) == 0.0
    assert ids.evidence_overlap([], [ref(1, 1)]) == 0.0


# ---- claim similarity --------------------------------------------------------------------


def test_claim_similarity() -> None:
    assert ids.claim_similarity("Orders ship free", "orders SHIP free!") == 1.0
    assert ids.claim_similarity("a b", "c d") == 0.0
    assert ids.claim_similarity("", "") == 0.0
    assert ids.claim_similarity("a b c d", "a b") == 0.5


# ---- minting -----------------------------------------------------------------------------


@pytest.mark.rule("BR-OUT-02")
@pytest.mark.parametrize(
    ("agent", "expected"),
    [
        ("business_rules", "BR-R-0001"),
        ("database_discovery", "DB-T-0001"),
        ("integration", "IN-X-0001"),
        ("architecture", "AR-C-0001"),
        ("full_kt", "KT-S-0001"),
    ],
)
def test_the_first_id_per_agent(agent: Agent, expected: str) -> None:
    assert assign_id(agent, "claim", [ref(1, 2)], []) == Assignment(expected, False)


def test_minting_continues_after_the_highest_number_of_the_same_prefix() -> None:
    existing = [
        stored("BR-R-0002", "x", ref(30, 31)),
        stored("BR-R-0009", "y", ref(32, 33)),
        stored("DB-T-0500", "z", ref(1, 1), agent="database_discovery"),
    ]
    assert assign_id("business_rules", "new", [ref(1, 2)], existing).id == "BR-R-0010"
    assert assign_id("database_discovery", "new", [ref(9, 9)], existing).id == "DB-T-0501"


def test_minting_goes_past_four_digits() -> None:
    existing = [stored("BR-R-9999", "x", ref(30, 31))]
    assert assign_id("business_rules", "n", [ref(1, 2)], existing).id == "BR-R-10000"


def test_minting_never_reuses_an_id_taken_in_this_run() -> None:
    first = assign_id("business_rules", "a", [ref(1, 2)], [])
    second = assign_id("business_rules", "b", [ref(5, 6)], [], taken={first.id})
    assert (first.id, second.id) == ("BR-R-0001", "BR-R-0002")


def test_an_unrecognised_stored_id_does_not_break_minting() -> None:
    existing = [stored("BR-R-0003", "x", ref(30, 31)), stored("legacy", "y", ref(32, 33))]
    assert assign_id("business_rules", "n", [ref(1, 2)], existing).id == "BR-R-0004"


# ---- matching ----------------------------------------------------------------------------


@pytest.mark.rule("BR-OUT-02")
def test_a_finding_with_unchanged_evidence_keeps_its_id() -> None:
    existing = [stored("BR-R-0007", "old wording", ref(1, 3), ref(10, 12))]
    got = assign_id("business_rules", "completely new wording", [ref(10, 12), ref(1, 3)], existing)
    assert got == Assignment("BR-R-0007", True)


def test_a_finding_of_another_agent_is_never_matched() -> None:
    existing = [stored("DB-T-0001", "c", ref(1, 3), agent="database_discovery")]
    assert assign_id("business_rules", "c", [ref(1, 3)], existing) == Assignment("BR-R-0001", False)


def test_below_the_threshold_a_new_id_is_minted() -> None:
    a, b, c, d, e = (ref(n, n) for n in (1, 3, 5, 7, 9))
    existing = [stored("BR-R-0001", "c", a, b, c, d, e)]
    assert assign_id("business_rules", "c", [a, b, c], existing).matched is False
    assert assign_id("business_rules", "c", [a, b, c, d], existing).matched is True  # 4 of 5


def test_only_candidates_at_or_above_the_threshold_are_considered() -> None:
    a, b = ref(1, 1), ref(3, 3)
    existing = [
        stored("BR-R-0001", "exactly the same words", a),
        stored("BR-R-0002", "different", a, b),
    ]
    got = assign_id("business_rules", "exactly the same words", [a], existing)
    assert got.id == "BR-R-0001"  # [a] scores 0.5 against the second, below the threshold
    both = assign_id("business_rules", "different", [a, b], existing)
    assert both.id == "BR-R-0002"


@pytest.mark.rule("BR-OUT-02")
def test_claim_similarity_breaks_a_tie_between_equal_evidence_scores() -> None:
    shared = ref(11, 14)
    existing = [
        stored("BR-R-0001", "threshold is 5 units", shared),
        stored("BR-R-0002", "threshold is 10 units", shared),
    ]
    assert (
        assign_id("business_rules", "threshold is 10 units", [shared], existing).id == "BR-R-0002"
    )
    assert assign_id("business_rules", "threshold is 5 units", [shared], existing).id == "BR-R-0001"


def test_the_lowest_number_breaks_a_complete_tie() -> None:
    shared = ref(11, 14)
    existing = [
        stored("BR-R-0010", "same claim", shared),
        stored("BR-R-0002", "same claim", shared),
    ]
    assert assign_id("business_rules", "same claim", [shared], existing).id == "BR-R-0002"


@pytest.mark.rule("BR-OUT-02")
def test_two_findings_on_the_same_lines_in_one_run_are_not_merged() -> None:
    # Business rules: two rules that differ only in a threshold are two findings.
    shared = ref(11, 14)
    existing = [stored("BR-R-0001", "free shipping at 500", shared)]
    first = assign_id("business_rules", "free shipping at 500", [shared], existing)
    second = assign_id(
        "business_rules", "free shipping at 1000", [shared], existing, taken={first.id}
    )
    assert first == Assignment("BR-R-0001", True)
    assert second == Assignment("BR-R-0002", False)


def test_assign_is_deterministic_for_any_order_of_the_stored_list() -> None:
    shared = ref(11, 14)
    existing = [stored(f"BR-R-{n:04d}", "same", shared) for n in (3, 1, 2)]
    assert assign_id("business_rules", "same", [shared], existing).id == "BR-R-0001"
    assert assign_id("business_rules", "same", [shared], reversed(existing)).id == "BR-R-0001"


# ---- the fixture findings, twice ----------------------------------------------------------


def run(rows: list[dict[str, Any]], stored_so_far: list[StoredFinding]) -> list[str]:
    taken: list[str] = []
    out: list[str] = []
    for row in rows:
        finding = row["finding"]
        evidence = [Evidence.model_validate(e) for e in finding["evidence"]]
        got = assign_id(finding["agent"], finding["claim"], evidence, stored_so_far, taken)
        taken.append(got.id)
        out.append(got.id)
        if not got.matched:
            stored_so_far.append(
                StoredFinding(got.id, finding["agent"], finding["claim"], tuple(evidence))
            )
    return out


@pytest.mark.rule("BR-OUT-02")
def test_running_the_fixture_findings_twice_keeps_every_id() -> None:
    path = Path(__file__).resolve().parents[2] / "evals" / "datasets" / "good_findings.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    with_evidence = [r for r in rows if r["finding"]["evidence"]]
    assert len(with_evidence) >= 20
    library: list[StoredFinding] = []
    first = run(with_evidence, library)
    assert len(set(first)) == len(first)  # every finding got its own ID
    snapshot_of_first = list(library)
    second = run(with_evidence, library)
    assert second == first
    assert library == snapshot_of_first  # nothing new was minted on the second run


# ---- Unknown findings (no evidence), OQ-13 ----------------------------------------------


def test_an_unknown_finding_reuses_an_identical_claim_ignoring_case_and_spacing() -> None:
    old = [stored("BR-R-0001", "The caller is not visible.")]
    again = assign_id("business_rules", "  the CALLER is   not visible. ", [], old)
    assert again == Assignment("BR-R-0001", True)


def test_a_reworded_unknown_claim_is_minted() -> None:
    old = [stored("BR-R-0001", "The caller is not visible.")]
    assert assign_id("business_rules", "The caller is hidden.", [], old) == Assignment(
        "BR-R-0002", False
    )


def test_an_unknown_never_matches_a_finding_with_evidence_or_another_agent_or_a_taken_id() -> None:
    claim = "Same words."
    with_evidence = [stored("BR-R-0001", claim, ref(1, 2))]
    assert assign_id("business_rules", claim, [], with_evidence).matched is False
    other = [stored("DB-T-0001", claim, agent="database_discovery")]
    assert assign_id("business_rules", claim, [], other).matched is False
    once = [stored("BR-R-0001", claim)]
    assert assign_id("business_rules", claim, [], once, taken={"BR-R-0001"}).matched is False


def test_a_finding_with_evidence_never_matches_a_stored_unknown() -> None:
    old = [stored("BR-R-0001", "Same words.")]
    assert assign_id("business_rules", "Same words.", [ref(1, 2)], old).matched is False


def test_the_lowest_number_wins_when_two_stored_unknowns_have_the_same_claim() -> None:
    old = [stored("BR-R-0003", "Same."), stored("BR-R-0002", "Same.")]
    assert assign_id("business_rules", "Same.", [], old) == Assignment("BR-R-0002", True)
