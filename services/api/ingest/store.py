"""The read-only snapshot store (BR-P-05). Layout: <root>/<snapshot_id>/{tree/, manifest.json}.

Nothing in the application writes into a stored snapshot. Files and directories are made
read-only on disk; the only mutation is deleting a whole snapshot (retention, BR-SEC-05).
"""

import json
import os
import shutil
import stat
from pathlib import Path

from services.api.models.snapshot import File, Snapshot

from .errors import SnapshotNotFoundError


def snapshot_dir(root: Path, snapshot_id: str) -> Path:
    if "/" in snapshot_id or "\\" in snapshot_id or snapshot_id.startswith("."):
        raise SnapshotNotFoundError(snapshot_id)
    return root / snapshot_id


def make_read_only(top: Path) -> None:
    """Strip write permission from every file and directory under top, then top itself."""
    for current, dirs, files in os.walk(top, topdown=False):
        for name in files:
            (Path(current) / name).chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        for name in dirs:
            (Path(current) / name).chmod(stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP)
    top.chmod(stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP)


def write_manifest(directory: Path, snapshot: Snapshot, files: tuple[File, ...]) -> None:
    payload = {
        "snapshot": snapshot.model_dump(mode="json"),
        "files": [f.model_dump(mode="json") for f in files],
    }
    (directory / "manifest.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")


def load_manifest(root: Path, snapshot_id: str) -> tuple[Snapshot, tuple[File, ...]]:
    path = snapshot_dir(root, snapshot_id) / "manifest.json"
    if not path.is_file():
        raise SnapshotNotFoundError(snapshot_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    return (
        Snapshot.model_validate(data["snapshot"]),
        tuple(File.model_validate(f) for f in data["files"]),
    )


def delete_snapshot(root: Path, snapshot_id: str) -> None:
    """Remove a snapshot and its derived files from the store (BR-SEC-05)."""
    directory = snapshot_dir(root, snapshot_id)
    if not directory.is_dir():
        raise SnapshotNotFoundError(snapshot_id)
    _remove_tree(directory)


def _remove_tree(directory: Path) -> None:
    # POSIX needs a writable directory to unlink; Windows refuses to delete a read-only file, so the
    # files are made writable too. Only a whole-snapshot delete does this (BR-SEC-05).
    for current, dirs, files in os.walk(directory):
        Path(current).chmod(stat.S_IRWXU)
        for name in dirs:
            (Path(current) / name).chmod(stat.S_IRWXU)
        for name in files:
            (Path(current) / name).chmod(stat.S_IRUSR | stat.S_IWUSR)
    shutil.rmtree(directory)
