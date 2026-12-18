"""Split SQL source into statements with line numbers (shared by the chunker and the DDL extractor).

One implementation, so a statement is the same unit for chunking and for the schema server.
Statements end at a semicolon token (the tokenizer ignores semicolons in strings and comments).
A procedure or trigger body that contains semicolons is therefore split into several statements;
this is a documented limit (docs/indexing.md).
"""

from dataclasses import dataclass

import sqlglot
from sqlglot import errors as sqlglot_errors


@dataclass(frozen=True)
class Statement:
    """One statement: its text and its 1-based inclusive line range in the file."""

    text: str
    start_line: int
    end_line: int


def split_statements(source: str) -> list[Statement] | None:
    """Statements of `source`, or None when the tokenizer cannot read it."""
    try:
        tokens = sqlglot.tokenize(source)
    except sqlglot_errors.SqlglotError:
        return None
    cuts = [tok.start for tok in tokens if tok.token_type.name == "SEMICOLON"]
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

    out: list[Statement] = []
    covered_to = 0  # last line already assigned
    for first_char, last_char in spans:
        text = source[first_char : last_char + 1]
        stripped = text.lstrip()
        if not stripped.strip(";").strip():
            continue
        start = max(line_of(first_char + len(text) - len(stripped)), covered_to + 1)
        end = line_of(last_char)
        if start > end:
            continue
        out.append(Statement(text, start, end))
        covered_to = end
    return out
