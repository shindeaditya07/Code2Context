"""Chunking (build-plan 2.1, spec section 7, FR-3).

Pure and synchronous: text in, chunk drafts out. A chunk is a 1-based inclusive line range of the
file, and its text is exactly those lines joined with LF, so re-reading the range from the file
reproduces the chunk text (data-contract Chunk). Hashes come from `findings/evidence.py`, the only
module that computes a content hash (AGENTS.md section 3).

Java is chunked with tree-sitter (class header and fields, then one chunk per method or
constructor, recursively for nested types). DDL is chunked with `sqlglot`. Everything else, and
anything a parser cannot handle, falls back to line windows. Fail safe: a parse problem makes the
file windowed, never partially chunked, so coverage never silently shrinks.
"""

from collections.abc import Iterator
from dataclasses import dataclass

import sqlglot
import tree_sitter_java
from sqlglot import errors as sqlglot_errors
from sqlglot import exp
from tree_sitter import Language, Node, Parser

from services.api.findings import evidence
from services.api.models.snapshot import ChunkKind

WINDOW_LINES = 60
WINDOW_OVERLAP = 10
# A method or class header longer than this is split into windows so one chunk stays embeddable.
MAX_CHUNK_LINES = 200

_JAVA = Language(tree_sitter_java.language())
_TYPE_NODES = {
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
    "annotation_type_declaration",
}
_MEMBER_NODES = {"method_declaration", "constructor_declaration", "compact_constructor_declaration"}
_BODY_NODES = {
    "class_body",
    "interface_body",
    "enum_body",
    "enum_body_declarations",
    "annotation_type_body",
}
_COMMENT_NODES = {"line_comment", "block_comment"}


@dataclass(frozen=True)
class ChunkDraft:
    """A chunk before embedding and masking (later phases add the id, masked text and vector)."""

    kind: ChunkKind
    symbol: str | None
    start_line: int
    end_line: int
    text: str
    content_hash: str


def chunk_file(path: str, text: str, language: str | None) -> list[ChunkDraft]:
    """Chunk one analysed file. Output is ordered by start line and deterministic."""
    lines = evidence.split_lines(text)
    if not lines:
        return []
    if language == "java":
        drafts = _chunk_java(lines)
    elif language == "sql":
        drafts = _chunk_sql(lines)
    else:
        drafts = None
    if drafts is None:  # not a language we parse, or a parser could not handle the file
        drafts = _windows(lines, 1, len(lines), None)
    return sorted(drafts, key=lambda c: (c.start_line, c.end_line))


def _make(
    lines: list[str], kind: ChunkKind, symbol: str | None, start: int, end: int
) -> ChunkDraft:
    body = "\n".join(lines[start - 1 : end])
    # hash_range, not hash_text(body): a range ending on a blank line must hash like the evidence
    # check does, which reads the range out of the whole file.
    return ChunkDraft(
        kind, symbol, start, end, body, evidence.hash_range("\n".join(lines), start, end)
    )


def _windows(
    lines: list[str],
    start: int,
    end: int,
    symbol: str | None,
    size: int = WINDOW_LINES,
    overlap: int = WINDOW_OVERLAP,
) -> list[ChunkDraft]:
    """Line windows over start..end inclusive; blank-only windows are skipped."""
    out: list[ChunkDraft] = []
    step = max(size - overlap, 1)
    pos = start
    while pos <= end:
        stop = min(pos + size - 1, end)
        if any(line.strip() for line in lines[pos - 1 : stop]):
            out.append(_make(lines, "window", symbol, pos, stop))
        if stop == end:
            break
        pos += step
    return out


def _bounded(
    lines: list[str], kind: ChunkKind, symbol: str | None, start: int, end: int
) -> list[ChunkDraft]:
    if end - start + 1 <= MAX_CHUNK_LINES:
        return [_make(lines, kind, symbol, start, end)]
    return _windows(lines, start, end, symbol)


# --- Java -------------------------------------------------------------------------------------


def _chunk_java(lines: list[str]) -> list[ChunkDraft] | None:
    parser = Parser(_JAVA)
    tree = parser.parse("\n".join(lines).encode("utf-8"))
    if tree.root_node.has_error:
        return None
    out: list[ChunkDraft] = []
    for node in tree.root_node.named_children:
        if node.type in _TYPE_NODES:
            out.extend(_java_type(node, lines, prefix=""))
    if not out:  # a file with no type (package-info, module-info): keep it searchable
        return None
    return out


def _name(node: Node) -> str:
    name = node.child_by_field_name("name")
    return name.text.decode("utf-8") if name is not None and name.text is not None else "?"


def _members(type_node: Node) -> Iterator[Node]:
    """Direct members of a type, looking through the body wrappers (enum bodies nest one level)."""
    for child in type_node.named_children:
        if child.type in _BODY_NODES:
            for member in child.named_children:
                if member.type == "enum_body_declarations":
                    yield from member.named_children
                else:
                    yield member


def _with_leading_comments(node: Node) -> int:
    """First 1-based line of the node, extended up over comments that touch it (javadoc)."""
    start = node.start_point.row
    prev = node.prev_named_sibling
    while prev is not None and prev.type in _COMMENT_NODES and prev.end_point.row >= start - 1:
        start = prev.start_point.row
        prev = prev.prev_named_sibling
    return start + 1


def _java_type(node: Node, lines: list[str], prefix: str) -> list[ChunkDraft]:
    symbol = prefix + _name(node)
    first = _with_leading_comments(node)
    members = list(_members(node))
    behaviour = [m for m in members if m.type in _MEMBER_NODES or m.type in _TYPE_NODES]
    # Header chunk: from the type's first line up to the line before its first method,
    # constructor or nested type, so fields and constants are searchable without duplicating bodies.
    header_end = node.end_point.row + 1
    if behaviour:
        header_end = _with_leading_comments(behaviour[0]) - 1
    out: list[ChunkDraft] = []
    if header_end >= first:
        out.extend(_bounded(lines, "class", symbol, first, header_end))
    for member in members:
        if member.type in _TYPE_NODES:
            out.extend(_java_type(member, lines, prefix=symbol + "."))
        elif member.type in _MEMBER_NODES:
            start = _with_leading_comments(member)
            end = member.end_point.row + 1
            out.extend(_bounded(lines, "method", f"{symbol}.{_name(member)}", start, end))
    return out


# --- SQL --------------------------------------------------------------------------------------


def _chunk_sql(lines: list[str]) -> list[ChunkDraft] | None:
    source = "\n".join(lines)
    try:
        tokens = sqlglot.tokenize(source)
    except sqlglot_errors.SqlglotError:
        return None
    cuts = [t.start for t in tokens if t.token_type.name == "SEMICOLON"]
    # Statement spans as (first_char, last_char) offsets; the last statement may lack a semicolon.
    spans: list[tuple[int, int]] = []
    begin = 0
    for cut in cuts:
        spans.append((begin, cut))
        begin = cut + 1
    if source[begin:].strip():
        spans.append((begin, len(source) - 1))

    def line_of(offset: int) -> int:
        return source.count("\n", 0, offset) + 1

    out: list[ChunkDraft] = []
    covered_to = 0  # last line already assigned
    for first_char, last_char in spans:
        statement = source[first_char : last_char + 1]
        stripped = statement.lstrip()
        if not stripped.strip(";").strip():
            continue
        start = max(line_of(first_char + len(statement) - len(stripped)), covered_to + 1)
        end = line_of(last_char)
        parsed = _parse_ddl(statement)
        if start > end:
            continue
        if parsed is None:
            out.extend(_windows(lines, start, end, None))
        else:
            out.extend(_bounded(lines, "sql_object", parsed, start, end))
        covered_to = end
    return out or None


def _parse_ddl(statement: str) -> str | None:
    """Symbol of a CREATE or ALTER statement, or None when it is not DDL or does not parse."""
    try:
        expression = sqlglot.parse_one(statement)
    except sqlglot_errors.SqlglotError:
        return None
    if not isinstance(expression, (exp.Create, exp.Alter)):
        return None
    table = expression.find(exp.Table)
    return table.name if table is not None else expression.sql()[:60]
