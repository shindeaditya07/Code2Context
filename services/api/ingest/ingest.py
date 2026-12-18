"""Snapshot ingest: the only way input enters the system (BR-IN-01, BR-IN-03, BR-P-05).

Intake into private staging, classification, a deterministic checksum, then an atomic move into
the read-only store. Re-ingesting the same input returns the existing snapshot unchanged
(snapshots are immutable, spec section 20).
"""

import hashlib
import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from services.api.findings import evidence
from services.api.models.snapshot import File, Snapshot, SourceKind

from . import sources
from .classify import classify, detect_language
from .errors import UnsupportedSourceError
from .intake import Intake
from .limits import IngestLimits
from .store import load_manifest, make_read_only, snapshot_dir, write_manifest

Clock = Callable[[], datetime]
_EXCLUDED_WITHOUT_TEXT = ("binary", "too_large")


@dataclass(frozen=True)
class IngestResult:
    snapshot: Snapshot
    files: tuple[File, ...]
    warnings: tuple[str, ...]
    created: bool  # False when the same input was already stored


def ingest_snapshot(
    *,
    kind: SourceKind,
    path: Path,
    project_id: UUID,
    store_root: Path,
    clock: Clock,
    limits: IngestLimits | None = None,
    ref: str | None = None,
) -> IngestResult:
    """Ingest a local directory, an archive file, or a commit of a local git repository."""
    limits = limits or IngestLimits()
    store_root.mkdir(parents=True, exist_ok=True)
    staging = store_root / f".staging-{uuid.uuid4().hex}"
    tree = staging / "tree"
    tree.mkdir(parents=True)
    try:
        return _ingest(kind, path, ref, project_id, store_root, staging, tree, clock, limits)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _ingest(
    kind: SourceKind,
    path: Path,
    ref: str | None,
    project_id: UUID,
    store_root: Path,
    staging: Path,
    tree: Path,
    clock: Clock,
    limits: IngestLimits,
) -> IngestResult:
    intake = Intake(tree, limits)
    now = clock()
    if kind == "local_path":
        sources.read_directory(path, intake)
        source_ref = now.astimezone(UTC).isoformat().replace("+00:00", "Z")  # BR-IN-01
    elif kind == "archive":
        sources.read_archive(path, intake, limits)
        source_ref = _file_sha256(path)
    elif kind == "git_ref":
        if ref is None:
            raise UnsupportedSourceError("git_ref needs a ref")
        commit = sources.resolve_git_commit(path, ref)
        sources.read_git_commit(path, commit, intake)
        source_ref = commit
    else:  # pragma: no cover - Literal exhausts the cases
        raise UnsupportedSourceError(f"unknown source kind {kind!r}")

    entries = intake.entries
    if not entries:
        raise UnsupportedSourceError("the input contains no files")

    files: list[File] = []
    for entry in entries:
        data = (tree / entry.path).read_bytes() if entry.staged else None
        reason = classify(entry.path, entry.size, data, limits)
        if reason in _EXCLUDED_WITHOUT_TEXT or data is None:
            content_hash, line_count, encoding = evidence.HASH_PREFIX + entry.raw_sha256, 0, None
        else:
            encoding = evidence.detect_encoding(data)
            text = evidence.decode_source(data, encoding)
            content_hash, line_count = evidence.hash_text(text), evidence.count_lines(text)
        if reason is not None:
            intake.drop_staged(entry.path)
        files.append(
            File(
                snapshot_id="snap_0000000000000000",  # replaced below, once the checksum is known
                path=entry.path,
                language=detect_language(entry.path),
                line_count=line_count,
                content_hash=content_hash,
                excluded_reason=reason,
                encoding=encoding,
            )
        )

    # Checksum over every regular file in the input (not only the analysed ones), so equal inputs
    # give equal checksums and an excluded file that changes still makes a new snapshot.
    digest = hashlib.sha256()
    for f in files:
        digest.update(f"{f.path}\0{f.content_hash}\n".encode())
    checksum = digest.hexdigest()
    snapshot_id = f"snap_{checksum[:16]}"
    files = [f.model_copy(update={"snapshot_id": snapshot_id}) for f in files]

    final = snapshot_dir(store_root, snapshot_id)
    if final.exists():
        snapshot, stored_files = load_manifest(store_root, snapshot_id)
        return IngestResult(snapshot, stored_files, tuple(intake.warnings), created=False)

    snapshot = Snapshot(
        snapshot_id=snapshot_id,
        project_id=project_id,
        source_kind=kind,
        source_ref=source_ref,
        checksum=checksum,
        created_at=now,
        file_count=len(files),
        line_count=sum(f.line_count for f in files if f.excluded_reason is None),
        read_only_path=str(final / "tree"),
    )
    write_manifest(staging, snapshot, tuple(files))
    try:
        os.replace(staging, final)  # atomic; fails if another ingest of the same input won the race
    except OSError:
        snapshot, stored = load_manifest(store_root, snapshot_id)
        return IngestResult(snapshot, stored, tuple(intake.warnings), created=False)
    make_read_only(final)
    return IngestResult(snapshot, tuple(files), tuple(intake.warnings), created=True)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()
