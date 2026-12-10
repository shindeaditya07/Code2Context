"""Typed ingest errors. Mapped to HTTP responses in one place later (AGENTS.md section 3)."""


class IngestError(Exception):
    """Base class: the input was refused."""


class SnapshotTooLargeError(IngestError):
    """A size, file-count or entry-count limit was exceeded (maps to 413)."""


class UnsafeInputError(IngestError):
    """Path traversal, link, device file or other unsafe entry (maps to 422)."""


class UnsupportedSourceError(IngestError):
    """The source kind or archive format is not supported (maps to 422)."""


class SnapshotNotFoundError(IngestError):
    """No snapshot with that ID is stored."""
