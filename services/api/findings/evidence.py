"""Evidence semantics in one place (AGENTS.md section 3): line numbering, range checks, CRLF
normalisation and content hashing. Nothing else in the code base computes a content hash.

Contract: docs/data-contract.md Conventions. Line numbers are 1-based and inclusive. The hash is
sha256 of the UTF-8 text of the range, CRLF normalised to LF, no trailing newline (assumption A5).
"""

import hashlib

HASH_PREFIX = "sha256:"


def decode_source(data: bytes) -> str:
    """Decode a source file. UTF-8 (BOM allowed) first; legacy Java and SQL are often Latin-1.

    Deterministic: the same bytes always give the same text, so the same hash. OQ-7 records that the
    original encoding is not stored.
    """
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n")


def split_lines(text: str) -> list[str]:
    """Lines of a text; a trailing newline does not add an empty last line."""
    lines = normalize_newlines(text).split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def count_lines(text: str) -> int:
    return len(split_lines(text))


def hash_text(text: str) -> str:
    """Hash of a whole text, normalised the same way as a line range."""
    body = "\n".join(split_lines(text))
    return HASH_PREFIX + hashlib.sha256(body.encode("utf-8")).hexdigest()


def hash_range(text: str, start_line: int, end_line: int) -> str:
    """Hash of lines start_line..end_line inclusive. Raises ValueError for an invalid range."""
    lines = split_lines(text)
    if start_line < 1 or start_line > end_line or end_line > len(lines):
        raise ValueError(f"line range {start_line}-{end_line} outside 1-{len(lines)}")
    body = "\n".join(lines[start_line - 1 : end_line])
    return HASH_PREFIX + hashlib.sha256(body.encode("utf-8")).hexdigest()


def hash_bytes(data: bytes) -> str:
    """Hash of raw bytes, for files that are not analysed as text."""
    return HASH_PREFIX + hashlib.sha256(data).hexdigest()
