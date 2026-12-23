import pytest

from services.api.findings import evidence as ev
from services.api.models.findings import Evidence


@pytest.mark.rule("BR-QA-04")
def test_crlf_and_lf_hash_the_same() -> None:
    assert ev.hash_range("a\r\nb\r\nc\r\n", 1, 2) == ev.hash_range("a\nb\nc\n", 1, 2)


def test_range_hash_ignores_trailing_newline_and_other_lines() -> None:
    assert ev.hash_range("a\nb\nc", 2, 2) == ev.hash_range("x\nb\ny\n", 2, 2)
    assert ev.hash_range("a\nb\n", 1, 2) == ev.hash_text("a\nb")


def test_different_text_different_hash() -> None:
    assert ev.hash_range("a\nb", 1, 2) != ev.hash_range("a\nB", 1, 2)


@pytest.mark.parametrize("start,end", [(0, 1), (2, 1), (1, 3)])
def test_invalid_ranges_raise(start: int, end: int) -> None:
    with pytest.raises(ValueError):
        ev.hash_range("a\nb\n", start, end)


def test_line_counting() -> None:
    assert ev.count_lines("") == 0
    assert ev.count_lines("a") == 1
    assert ev.count_lines("a\n") == 1
    assert ev.count_lines("a\n\n") == 2
    assert ev.count_lines("a\r\nb\r\n") == 2


def test_detect_encoding_order_utf8_then_cp1252_then_latin1() -> None:
    assert ev.detect_encoding("café".encode()) == "utf-8"
    assert ev.detect_encoding(b"\xef\xbb\xbfabc") == "utf-8"
    assert ev.detect_encoding(b"caf\xe9 \x93q\x94") == "cp1252"  # curly quotes
    assert ev.detect_encoding(b"caf\xe9 \x81") == "latin-1"  # 0x81 is undefined in cp1252


def test_decode_uses_the_stored_encoding() -> None:
    assert ev.decode_source("café".encode(), "utf-8") == "café"
    assert ev.decode_source(b"\xef\xbb\xbfabc", "utf-8") == "abc"
    assert ev.decode_source(b"\x93q\x94", "cp1252") == "\u201cq\u201d"
    assert ev.decode_source(b"caf\xe9 \x81", "latin-1") == "caf\u00e9 \x81"
    # pinned: the same bytes decode differently under another stored encoding, so no re-detection
    assert ev.decode_source(b"\x93", "latin-1") != ev.decode_source(b"\x93", "cp1252")


def test_raw_bytes_hash_format() -> None:
    assert ev.hash_bytes(b"x").startswith("sha256:") and len(ev.hash_bytes(b"x")) == 71


def _ref(start: int, end: int, text: str = "a\nb\nc\n", file: str = "F.java") -> Evidence:
    return Evidence(
        file=file, start_line=start, end_line=end, content_hash=ev.hash_range(text, start, end)
    )


@pytest.mark.rule("BR-QA-04")
def test_verify_ref_ok_for_a_matching_reference() -> None:
    assert ev.verify_ref(_ref(1, 2), {"F.java": "a\nb\nc\n"}.get) == "ok"


@pytest.mark.rule("BR-QA-04")
@pytest.mark.parametrize(
    ("ref", "files", "expected"),
    [
        (_ref(1, 2, file="../x"), {}, "unsafe_path"),
        (_ref(1, 2, file="/etc/x"), {}, "unsafe_path"),
        (_ref(1, 2, file="a\\b"), {}, "unsafe_path"),
        (_ref(1, 2), {}, "missing_file"),
        (_ref(1, 2), {"F.java": "a\n"}, "range_outside"),
        (_ref(1, 2), {"F.java": "a\nB\n"}, "hash_mismatch"),
    ],
)
def test_verify_ref_reports_each_failure(
    ref: Evidence, files: dict[str, str], expected: str
) -> None:
    assert ev.verify_ref(ref, files.get) == expected


@pytest.mark.rule("BR-QA-04")
def test_verify_ref_lets_reader_errors_propagate() -> None:
    def broken(path: str) -> str | None:
        raise OSError("store down")

    with pytest.raises(OSError):
        ev.verify_ref(_ref(1, 2), broken)
