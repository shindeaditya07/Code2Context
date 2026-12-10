"""Intake: collects files from any source into a private staging directory under hard limits.

Sources (directory, zip, tar, git archive) all feed add_file(), so limits, path checks and
hashing exist once. Symlinks and special files are never followed or stored.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from .errors import SnapshotTooLargeError, UnsafeInputError
from .limits import IngestLimits
from .paths import clean_relpath

_CHUNK = 64 * 1024


@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    raw_sha256: str
    staged: bool  # False for files over max_file_bytes: hashed, never stored


class Intake:
    def __init__(self, staging_tree: Path, limits: IngestLimits) -> None:
        self._tree = staging_tree
        self._limits = limits
        self._entries: dict[str, Entry] = {}
        self._total_bytes = 0
        self.warnings: list[str] = []

    @property
    def entries(self) -> list[Entry]:
        return [self._entries[p] for p in sorted(self._entries)]

    def add_file(self, raw_path: str, stream: IO[bytes]) -> None:
        path = clean_relpath(raw_path)
        if path in self._entries:
            raise UnsafeInputError(f"duplicate path in input: {path!r}")
        if len(self._entries) >= self._limits.max_files:
            raise SnapshotTooLargeError(f"more than {self._limits.max_files} files")

        digest = hashlib.sha256()
        size = 0
        sink = None
        target: Path | None = None
        try:
            while chunk := stream.read(_CHUNK):
                size += len(chunk)
                self._total_bytes += len(chunk)
                if self._total_bytes > self._limits.max_snapshot_bytes:
                    raise SnapshotTooLargeError(
                        f"input exceeds {self._limits.max_snapshot_bytes} bytes"
                    )
                digest.update(chunk)
                if size <= self._limits.max_file_bytes:
                    if sink is None:
                        target = self._tree / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        sink = target.open("wb")
                    sink.write(chunk)
                elif sink is not None:  # grew past the per-file limit: drop what was written
                    sink.close()
                    sink = None
                    if target is not None:
                        target.unlink()
        finally:
            if sink is not None:
                sink.close()
        staged = size <= self._limits.max_file_bytes
        if staged and target is None:  # empty file
            target = self._tree / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
        self._entries[path] = Entry(path, size, digest.hexdigest(), staged)

    def drop_staged(self, path: str) -> None:
        """Remove an excluded file's content from staging; the entry stays in the manifest."""
        entry = self._entries[path]
        if entry.staged:
            target = self._tree / path
            target.unlink()
            for parent in target.parents:  # do not leave empty directories behind
                if parent == self._tree or any(parent.iterdir()):
                    break
                parent.rmdir()
            self._entries[path] = Entry(path, entry.size, entry.raw_sha256, staged=False)
