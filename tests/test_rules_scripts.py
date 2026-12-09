import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import rules_common as rc  # noqa: E402


@pytest.mark.rule("BR-CC-02")
def test_sha_ignores_crlf_but_detects_edits(tmp_path: Path) -> None:
    lf, crlf, edited = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    lf.write_bytes(b"one\ntwo\n")
    crlf.write_bytes(b"one\r\ntwo\r\n")
    edited.write_bytes(b"one\ntwo!\n")
    assert rc.rules_sha256(lf) == rc.rules_sha256(crlf)
    assert rc.rules_sha256(lf) != rc.rules_sha256(edited)


def test_rule_id_pattern_skips_finding_ids() -> None:
    assert rc.RULE_ID.findall("see BR-CF-03 and BR-R-0042 and BR-P-01.") == ["BR-CF-03", "BR-P-01"]


def test_defined_ids_and_version(tmp_path: Path) -> None:
    doc = tmp_path / "r.md"
    doc.write_text("**Document status:** Draft v9\n- **BR-CC-01** a\n- **BR-CC-02 Title.** b\n")
    assert rc.defined_rule_ids(doc) == {"BR-CC-01", "BR-CC-02"}
    assert rc.rules_version(doc) == "Draft v9"


def test_tagged_rule_ids(tmp_path: Path) -> None:
    t = tmp_path / "test_x.py"
    t.write_text('import pytest\n@pytest.mark.rule("BR-CC-03")\ndef test_a(): ...\n')
    assert rc.tagged_rule_ids([t]) == {"BR-CC-03"}
