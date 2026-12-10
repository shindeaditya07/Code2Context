"""Path safety: every path inside a snapshot is relative, POSIX and cannot leave the root."""

from pathlib import Path, PurePosixPath

from .errors import UnsafeInputError


def clean_relpath(raw: str) -> str:
    """Validate an entry path from an archive or directory walk; return it POSIX-normalised."""
    if not raw or "\x00" in raw:
        raise UnsafeInputError("empty or NUL path")
    posix = raw.replace("\\", "/")
    path = PurePosixPath(posix)
    if path.is_absolute() or (len(posix) > 1 and posix[1] == ":"):
        raise UnsafeInputError(f"absolute path refused: {raw!r}")
    parts = [p for p in path.parts if p != "."]
    if not parts or any(p == ".." for p in parts):
        raise UnsafeInputError(f"path traversal refused: {raw!r}")
    return "/".join(parts)


def resolve_inside(root: Path, rel: str) -> Path:
    """Resolve rel under root, refusing '..' and any symlink that points outside root."""
    candidate = (root / clean_relpath(rel)).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise UnsafeInputError(f"path escapes the snapshot root: {rel!r}")
    return candidate
