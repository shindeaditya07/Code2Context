"""Chunking (build-plan 2.1). Golden checks: a chunk's range re-read from the file reproduces its
text exactly, and its hash equals the evidence hash of that range."""

from pathlib import Path

import pytest

from services.api.findings import evidence
from services.api.indexing import chunker
from services.api.indexing.chunker import ChunkDraft, chunk_file

JAVA = """package a;

/** The A class. */
public class A {
  int f;

  /** Does m. */
  void m(int x) {
    if (x > 1) {
      f = x;
    }
  }

  A() {}

  static class In {
    int q;
    void z() {}
  }
}

interface I {
  void q();
}

enum E {
  X;
  void e() {}
}
"""

SQL = """-- orders
CREATE TABLE orders (
  id INT PRIMARY KEY,
  note VARCHAR(10) DEFAULT 'a;b'
);
INSERT INTO orders VALUES (1, 'x');
ALTER TABLE orders ADD CONSTRAINT fk FOREIGN KEY (id) REFERENCES t(id);
CREATE INDEX i ON orders(id)
"""


def assert_reproducible(text: str, chunks: list[ChunkDraft]) -> None:
    lines = evidence.split_lines(text)
    for c in chunks:
        assert 1 <= c.start_line <= c.end_line <= len(lines)
        assert c.text == "\n".join(lines[c.start_line - 1 : c.end_line])
        assert c.content_hash == evidence.hash_range(text, c.start_line, c.end_line)


def by_symbol(chunks: list[ChunkDraft]) -> dict[str | None, ChunkDraft]:
    return {c.symbol: c for c in chunks}


def test_java_chunks_classes_and_methods_with_symbols() -> None:
    chunks = chunk_file("A.java", JAVA, "java")
    assert_reproducible(JAVA, chunks)
    got = {(c.kind, c.symbol) for c in chunks}
    assert ("class", "A") in got
    assert ("method", "A.m") in got
    assert ("method", "A.A") in got  # constructor
    assert ("class", "A.In") in got
    assert ("method", "A.In.z") in got
    assert ("method", "I.q") in got
    assert ("method", "E.e") in got
    assert ("class", "E") in got  # enum constant X is in the header chunk


def test_method_chunk_includes_its_javadoc_and_not_its_neighbours() -> None:
    m = by_symbol(chunk_file("A.java", JAVA, "java"))["A.m"]
    assert m.text.startswith("  /** Does m. */")
    assert m.text.rstrip().endswith("}")
    assert "A() {}" not in m.text


def test_class_header_stops_before_the_first_method() -> None:
    header = by_symbol(chunk_file("A.java", JAVA, "java"))["A"]
    assert "int f;" in header.text
    assert "void m" not in header.text


def test_chunks_do_not_overlap_and_are_ordered_for_java() -> None:
    chunks = chunk_file("A.java", JAVA, "java")
    assert chunks == sorted(chunks, key=lambda c: (c.start_line, c.end_line))
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert a.end_line < b.start_line


def test_every_code_line_is_covered_except_closing_braces() -> None:
    lines = evidence.split_lines(JAVA)
    covered = {
        n for c in chunk_file("A.java", JAVA, "java") for n in range(c.start_line, c.end_line + 1)
    }
    for i, line in enumerate(lines, 1):
        if line.strip() not in {"", "}"} and not line.startswith(("package", "import")):
            assert i in covered, (i, line)


def test_crlf_input_gives_the_same_chunks() -> None:
    assert chunk_file("A.java", JAVA.replace("\n", "\r\n"), "java") == chunk_file(
        "A.java", JAVA, "java"
    )


def test_deterministic() -> None:
    assert chunk_file("A.java", JAVA, "java") == chunk_file("A.java", JAVA, "java")


def test_unparseable_java_falls_back_to_windows_over_the_whole_file() -> None:
    broken = "public class A {\n  void m( {\n"
    chunks = chunk_file("A.java", broken, "java")
    assert chunks and all(c.kind == "window" for c in chunks)
    assert_reproducible(broken, chunks)


def test_java_file_without_a_type_is_windowed() -> None:
    text = "package a.b;\n"
    chunks = chunk_file("package-info.java", text, "java")
    assert [c.kind for c in chunks] == ["window"]


def test_oversize_method_is_split_into_windows_with_its_symbol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chunker, "MAX_CHUNK_LINES", 5)
    body = "\n".join(f"    int v{i} = {i};" for i in range(150))
    text = f"class Big {{\n  void m() {{\n{body}\n  }}\n}}\n"
    chunks = chunk_file("Big.java", text, "java")
    assert_reproducible(text, chunks)
    parts = [c for c in chunks if c.symbol == "Big.m"]
    assert len(parts) > 1 and all(c.kind == "window" for c in parts)


def test_sql_ddl_chunks_per_statement() -> None:
    chunks = chunk_file("s.sql", SQL, "sql")
    assert_reproducible(SQL, chunks)
    kinds = [(c.kind, c.symbol, c.start_line, c.end_line) for c in chunks]
    assert kinds[0] == ("sql_object", "orders", 1, 5)  # leading comment included, ';' in string ok
    assert ("sql_object", "orders", 7, 7) in kinds  # ALTER TABLE
    assert ("sql_object", "orders", 8, 8) in kinds  # last statement without a semicolon
    assert any(k[0] == "window" and k[2] == 6 for k in kinds)  # the INSERT is not DDL


def test_unparseable_sql_statement_becomes_a_window_not_an_error() -> None:
    text = "CREATE TABLE ok (id INT);\nCREATE TABLE ((( broken;\n"
    chunks = chunk_file("s.sql", text, "sql")
    assert_reproducible(text, chunks)
    assert chunks[0].kind == "sql_object"
    assert chunks[-1].kind == "window"


def test_sql_without_statements_is_windowed() -> None:
    text = "-- only a comment\n"
    chunks = chunk_file("s.sql", text, "sql")
    assert [c.kind for c in chunks] == ["window"]


def test_other_files_are_windowed_with_overlap() -> None:
    text = "\n".join(f"k{i}=v{i}" for i in range(150)) + "\n"
    chunks = chunk_file("app.properties", text, "properties")
    assert_reproducible(text, chunks)
    assert chunks[0].start_line == 1 and chunks[-1].end_line == 150
    assert chunks[1].start_line == chunks[0].end_line - chunker.WINDOW_OVERLAP + 1


def test_empty_and_blank_files_give_no_chunks() -> None:
    assert chunk_file("a.txt", "", None) == []
    assert chunk_file("a.txt", "\n\n  \n", None) == []


def test_tiny_fixture_files_chunk_and_reproduce() -> None:
    root = Path(__file__).parents[1] / "fixtures" / "tiny"
    seen = 0
    for p in sorted(root.rglob("*")):
        if p.suffix in {".java", ".sql"}:
            text = evidence.decode_source(p.read_bytes(), evidence.detect_encoding(p.read_bytes()))
            chunks = chunk_file(p.name, text, "java" if p.suffix == ".java" else "sql")
            assert chunks
            assert_reproducible(text, chunks)
            seen += 1
    assert seen == 2


@pytest.mark.parametrize("ending", ["\n", "\n\n", "\n\n\n"])
def test_a_file_ending_in_blank_lines_chunks_and_hashes_like_the_evidence_check(
    ending: str,
) -> None:
    """Regression: found on the real jpetstore-6 LICENSE (it ends with a blank line). A window that
    reached the last, blank line failed because the lines were joined and split again."""
    text = "\n".join(f"line {i}" for i in range(1, 121)) + ending
    chunks = chunk_file("NOTICE.txt", text, None)
    assert chunks and chunks[-1].end_line == len(evidence.split_lines(text))
    for chunk in chunks:
        assert chunk.content_hash == evidence.hash_range(text, chunk.start_line, chunk.end_line)
