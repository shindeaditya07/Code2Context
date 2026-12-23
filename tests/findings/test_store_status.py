"""The pure parts of findings/store.py. The database parts are tested in tests/db."""

import pytest

from services.api.findings import store


@pytest.mark.rule("BR-P-04")
def test_a_finding_is_candidate_until_a_review_exists() -> None:
    assert store.derive_status(None) == "Candidate"


@pytest.mark.rule("BR-P-04")
@pytest.mark.parametrize(
    ("decision", "status"),
    [
        ("under_review", "Under Review"),
        ("verified", "Verified"),
        ("rejected", "Rejected"),
        ("needs_evidence", "Needs Evidence"),
    ],
)
def test_the_latest_review_decides_the_status(decision: str, status: str) -> None:
    assert store.derive_status(decision) == status


def test_confidence_ranks_are_ordered() -> None:
    ranks = store.CONFIDENCE_RANK
    assert ranks["Unknown"] < ranks["Guessing"] < ranks["Likely"] < ranks["Certain"]
