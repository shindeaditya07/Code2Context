"""Evidence semantics in one place (AGENTS.md section 3): line numbering, range checks, CRLF
normalisation and content hashing. Nothing else in the code base computes a content hash.

Contract: docs/data-contract.md Conventions. Line numbers are 1-based and inclusive. The hash is
sha256 of the UTF-8 text of the range, CRLF normalised to LF, no trailing newline (assumption A5).
"""

import hashlib
from collections.abc import Callable, Sequence
from pathlib import PurePosixPath
from typing import Literal

from services.api.models.findings import Evidence
from services.api.models.snapshot import Encoding

HASH_PREFIX = "sha256:"


def detect_encoding(data: bytes) -> Encoding:
    """Pick how to decode a source file, once, at ingest (OQ-7).

    UTF-8 (BOM allowed), then cp1252, then Latin-1 for files that use the five bytes cp1252 leaves
    undefined. The result is stored on the File row; readers pass it back to `decode_source` and
    never detect again, so a later change here cannot alter an existing snapshot.
    """
    try:
        data.decode("utf-8-sig")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        data.decode("cp1252")
        return "cp1252"
    except UnicodeDecodeError:
        return "latin-1"


def decode_source(data: bytes, encoding: Encoding) -> str:
    """Decode with the stored encoding: same bytes and encoding give the same text and hash."""
    return data.decode("utf-8-sig" if encoding == "utf-8" else encoding)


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


def hash_line_range(lines: Sequence[str], start_line: int, end_line: int) -> str:
    """Hash of lines start_line..end_line inclusive of an already split text (same semantics as
    `hash_range`). Raises ValueError for an invalid range."""
    if start_line < 1 or start_line > end_line or end_line > len(lines):
        raise ValueError(f"line range {start_line}-{end_line} outside 1-{len(lines)}")
    body = "\n".join(lines[start_line - 1 : end_line])
    return HASH_PREFIX + hashlib.sha256(body.encode("utf-8")).hexdigest()


def hash_range(text: str, start_line: int, end_line: int) -> str:
    """Hash of lines start_line..end_line inclusive. Raises ValueError for an invalid range."""
    return hash_line_range(split_lines(text), start_line, end_line)


def hash_bytes(data: bytes) -> str:
    """Hash of raw bytes, for files that are not analysed as text."""
    return HASH_PREFIX + hashlib.sha256(data).hexdigest()


RefStatus = Literal["ok", "unsafe_path", "missing_file", "range_outside", "hash_mismatch"]


def is_unsafe_path(path: str) -> bool:
    """A path an agent may not cite: absolute, with `..`, or using a backslash (invariant 7)."""
    posix = PurePosixPath(path)
    return posix.is_absolute() or ".." in posix.parts or "\\" in path


def verify_ref(ref: Evidence, read: Callable[[str], str | None]) -> RefStatus:
    """Check one evidence reference against the snapshot (BR-QA-04, FR-7).

    `read` returns the text of a snapshot file or None when it does not exist; an error it raises
    propagates, because the caller must fail closed (an error is never "ok"). The reference is never
    corrected: a wrong range or hash is reported, not repaired.
    """
    if is_unsafe_path(ref.file):
        return "unsafe_path"
    text = read(ref.file)
    if text is None:
        return "missing_file"
    try:
        actual = hash_range(text, ref.start_line, ref.end_line)
    except ValueError:
        return "range_outside"
    return "ok" if actual == ref.content_hash else "hash_mismatch"
