import json
import re
import time
from pathlib import Path

import pytest

from services.api.masking import mask_text
from services.api.masking.entropy import looks_like_secret, shannon_entropy

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _secrets() -> list[dict[str, object]]:
    rows = [json.loads(ln) for ln in (FIXTURES / "secrets.jsonl").read_text().splitlines() if ln]
    for row in rows:
        parts = [str(p) for p in row["parts"]]
        row["secret"] = "".join(parts)
        row["text"] = str(row["template"]).replace("{0}", row["secret"])
    return rows


def _benign() -> list[dict[str, str]]:
    return [json.loads(ln) for ln in (FIXTURES / "benign.jsonl").read_text().splitlines() if ln]


SECRETS = _secrets()


@pytest.mark.rule("BR-SEC-01")
@pytest.mark.parametrize("row", SECRETS, ids=[str(r["id"]) for r in SECRETS])
def test_every_seeded_secret_is_masked(row: dict[str, object]) -> None:
    result = mask_text(str(row["text"]))
    assert str(row["secret"]) not in result.text
    assert row["type"] in {e.type for e in result.events}


@pytest.mark.rule("BR-SEC-01")
def test_events_carry_type_and_count_never_the_value() -> None:
    text = "\n".join(str(r["text"]) for r in SECRETS)
    result = mask_text(text)
    assert sum(e.count for e in result.events) >= len(SECRETS)
    dumped = json.dumps([e.model_dump() for e in result.events])
    for row in SECRETS:
        assert str(row["secret"]) not in dumped
    assert all(set(e.model_dump()) == {"type", "count"} for e in result.events)


@pytest.mark.parametrize("row", _benign(), ids=[r["id"] for r in _benign()])
def test_benign_code_is_left_alone(row: dict[str, str]) -> None:
    result = mask_text(row["text"])
    assert result.text == row["text"]
    assert result.events == ()


def test_private_key_block_masked_and_line_count_kept() -> None:
    body = "\n".join(["MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" + str(i) for i in range(5)])
    key = "-----BEGIN RSA " + "PRIVATE KEY-----\n" + body + "\n-----END RSA " + "PRIVATE KEY-----"
    text = "before\n" + key + "\nafter"
    result = mask_text(text)
    assert "MIIEvQIB" not in result.text
    assert result.text.count("\n") == text.count("\n")  # evidence line numbers still line up
    assert result.text.startswith("before\n") and result.text.endswith("\nafter")
    assert [(e.type, e.count) for e in result.events] == [("private_key", 1)]


def test_truncated_private_key_masked_to_end_of_text() -> None:
    text = "-----BEGIN " + "PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\nnot closed"
    result = mask_text(text)
    assert "MIIEvQ" not in result.text and "not closed" not in result.text


@pytest.mark.rule("BR-SEC-01")
def test_masking_is_idempotent() -> None:
    once = mask_text("\n".join(str(r["text"]) for r in SECRETS))
    twice = mask_text(once.text)
    assert twice.text == once.text
    assert twice.events == ()


def test_counts_are_aggregated_per_type() -> None:
    result = mask_text("a.password=hunter22x\nb.password=another99y")
    assert [(e.type, e.count) for e in result.events] == [("credential_assignment", 2)]


def test_non_string_input_fails_closed() -> None:
    with pytest.raises(TypeError):
        mask_text(b"password=abc")  # type: ignore[arg-type]


def test_hostile_input_is_fast() -> None:
    nasty = "password=" + "a" * 50_000 + "\n" + "-----BEGIN PRIVATE KEY-----" * 2000
    nasty += "A" * 200_000 + "=" * 5000 + " " + "[" * 50_000
    start = time.perf_counter()
    mask_text(nasty)
    assert time.perf_counter() - start < 5


def test_masked_placeholder_is_not_a_new_secret() -> None:
    assert not re.search(r"[A-Za-z0-9+/_-]{24,}", "[MASKED:credential_assignment]")


def test_entropy_helpers() -> None:
    assert shannon_entropy("") == 0.0
    assert shannon_entropy("aaaa") == 0.0
    assert not looks_like_secret("9f86d081884c7d659a2feaa0c55ad015")  # md5-length hex digest
    assert not looks_like_secret("getCustomerAccountBalanceForReporting")  # no digits
    assert looks_like_secret("Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MGFiY2RlZg")
