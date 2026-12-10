"""Readers for each source kind. They only feed Intake; none writes outside staging."""

import io
import os
import re
import stat
import subprocess
import tarfile
import threading
import zipfile
from collections.abc import Buffer
from pathlib import Path
from typing import IO

from .classify import VCS_DIRS
from .errors import SnapshotTooLargeError, UnsafeInputError, UnsupportedSourceError
from .intake import Intake
from .limits import IngestLimits

_REF = re.compile(r"^[A-Za-z0-9._/@^~-]{1,200}$")
GIT_TIMEOUT_SECONDS = 120


def read_directory(root: Path, intake: Intake) -> None:
    """Walk a directory. Symlinks, devices and VCS metadata are skipped, with a warning."""
    if not root.is_dir():
        raise UnsupportedSourceError(f"not a directory: {root}")
    skipped_links = 0
    for current, dirs, files in os.walk(root, followlinks=False):
        here = Path(current)
        kept = []
        for d in sorted(dirs):
            if (here / d).is_symlink():
                skipped_links += 1
            elif d not in VCS_DIRS:
                kept.append(d)
        dirs[:] = kept
        for name in sorted(files):
            file_path = here / name
            mode = file_path.lstat().st_mode
            if stat.S_ISLNK(mode):
                skipped_links += 1
            elif stat.S_ISREG(mode):
                with file_path.open("rb") as handle:
                    intake.add_file(file_path.relative_to(root).as_posix(), handle)
            else:
                skipped_links += 1  # device, socket or fifo
    if skipped_links:
        intake.warnings.append(f"{skipped_links} symlink or special entries were not followed")


def read_archive(path: Path, intake: Intake, limits: IngestLimits) -> None:
    if zipfile.is_zipfile(path):
        _read_zip(path, intake, limits)
    elif tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as archive:
            _read_tar(archive, intake, limits)
    else:
        raise UnsupportedSourceError("archive must be zip, tar, tar.gz or tgz")


def _read_zip(path: Path, intake: Intake, limits: IngestLimits) -> None:
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > limits.max_files:
            raise SnapshotTooLargeError(f"archive has more than {limits.max_files} entries")
        for info in infos:
            if info.is_dir():
                continue
            mode = info.external_attr >> 16
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):  # 0: no type bits recorded
                raise UnsafeInputError(f"link or special entry refused: {info.filename!r}")
            # Streaming read: Intake counts the bytes actually produced, not the size in the header.
            with archive.open(info) as handle:
                intake.add_file(info.filename, handle)


def _read_tar(archive: tarfile.TarFile, intake: Intake, limits: IngestLimits) -> None:
    count = 0
    for member in archive:
        count += 1
        if count > limits.max_files:
            raise SnapshotTooLargeError(f"archive has more than {limits.max_files} entries")
        if member.isdir():
            continue
        if not member.isreg():
            raise UnsafeInputError(f"link or special entry refused: {member.name!r}")
        handle = archive.extractfile(member)
        if handle is None:
            raise UnsafeInputError(f"unreadable entry: {member.name!r}")
        with handle:
            intake.add_file(member.name, handle)


def resolve_git_commit(repo: Path, ref: str) -> str:
    """Resolve a ref in a local repository to a commit hash. No network (BR-IN-02)."""
    if not _REF.fullmatch(ref) or ref.startswith("-"):
        raise UnsupportedSourceError(f"refused git ref: {ref!r}")
    out = _git(repo, ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"])
    commit = out.decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise UnsupportedSourceError(f"unexpected git output for {ref!r}")
    return commit


class _Bounded(io.RawIOBase):
    """Reads exactly `size` bytes from a stream, so one blob cannot read into the next."""

    def __init__(self, stream: IO[bytes], size: int) -> None:
        self._stream = stream
        self._left = size

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast("B")
        if self._left <= 0:
            return 0
        data = self._stream.read(min(len(view), self._left))
        if not data:
            raise UnsupportedSourceError("git ended before the blob was complete")
        view[: len(data)] = data
        self._left -= len(data)
        return len(data)

    def drain(self) -> None:
        while self._left > 0:
            self.read(65536)


def read_git_commit(repo: Path, commit: str, intake: Intake) -> None:
    """Read every blob of one commit with `git ls-tree` and `git cat-file`.

    Used instead of `git archive` because archive silently honours `export-ignore` attributes and
    would drop files. Symlinks and submodules are skipped with a warning. No hooks run, no network.
    """
    listing = _git(repo, ["ls-tree", "-r", "-z", "--full-tree", commit])
    blobs: list[tuple[str, str]] = []
    skipped = 0
    for record in listing.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, kind, sha = meta.decode().split()
        if kind != "blob" or mode == "120000":
            skipped += 1
            continue
        try:
            blobs.append((sha, raw_path.decode("utf-8")))
        except UnicodeDecodeError as exc:
            raise UnsafeInputError("a path in the repository is not valid UTF-8") from exc
    if skipped:
        intake.warnings.append(f"{skipped} symlink or submodule entries were not followed")

    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        ["git", "-C", str(repo), "cat-file", "--batch"],  # noqa: S607
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=_git_env(),
    )
    timer = threading.Timer(GIT_TIMEOUT_SECONDS * 10, proc.kill)
    timer.start()
    try:
        assert proc.stdin is not None and proc.stdout is not None  # noqa: S101 - pipes requested
        for sha, path in blobs:
            proc.stdin.write(sha.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob":
                raise UnsupportedSourceError(f"git could not read object {sha}")
            body = _Bounded(proc.stdout, int(header[2]))
            intake.add_file(path, io.BufferedReader(body))
            body.drain()
            proc.stdout.read(1)  # the newline git prints after each object
    finally:
        timer.cancel()
        proc.kill()
        proc.wait()


def _git(repo: Path, args: list[str]) -> bytes:
    if not (repo / ".git").exists() and not (repo / "HEAD").exists():
        raise UnsupportedSourceError(f"not a git repository: {repo}")
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, validated ref, no shell
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            check=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=_git_env(),
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise UnsupportedSourceError("git could not read that repository or ref") from exc
    return done.stdout


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
