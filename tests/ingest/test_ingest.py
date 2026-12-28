import hashlib
import io
import os
import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from services.api.findings import evidence
from services.api.ingest import IngestLimits, ingest_snapshot
from services.api.ingest.errors import (
    SnapshotNotFoundError,
    SnapshotTooLargeError,
    UnsafeInputError,
    UnsupportedSourceError,
)
from services.api.ingest.paths import clean_relpath, resolve_inside
from services.api.ingest.store import delete_snapshot, load_manifest

from .conftest import PROJECT, fixed_clock, git, later_clock, write


def run_ingest(path: Path, store: Path, kind: str = "local_path", **kw):  # type: ignore[no-untyped-def]
    return ingest_snapshot(
        kind=kind,  # type: ignore[arg-type]
        path=path,
        project_id=PROJECT,
        store_root=store,
        clock=kw.pop("clock", fixed_clock),
        **kw,
    )


def reasons(result) -> dict[str, str | None]:  # type: ignore[no-untyped-def]
    return {f.path: f.excluded_reason for f in result.files}


@pytest.mark.rule("BR-IN-03")
def test_exclusions_carry_reasons(project_dir: Path, tmp_path: Path) -> None:
    result = run_ingest(project_dir, tmp_path / "store", limits=IngestLimits(max_file_bytes=1000))
    write(project_dir, "data/huge.txt", "x" * 2000)
    result = run_ingest(project_dir, tmp_path / "store2", limits=IngestLimits(max_file_bytes=1000))
    r = reasons(result)
    assert r["src/main/java/com/acme/Order.java"] is None
    assert r["db/schema.sql"] is None
    assert r["lib/util.jar"] == "binary"
    assert r["web/app.min.js"] == "minified"
    assert r["src/gen/Dto.java"] == "generated"
    assert r["node_modules/left-pad/index.js"] == "vendored"
    assert r["data/dump.csv"] == "data_file"
    assert r["data/huge.txt"] == "too_large"


def test_languages_and_counts(project_dir: Path, tmp_path: Path) -> None:
    result = run_ingest(project_dir, tmp_path / "store")
    langs = {f.path: f.language for f in result.files}
    assert langs["src/main/java/com/acme/Order.java"] == "java"
    assert langs["db/schema.sql"] == "sql"
    assert langs["config/app.properties"] == "properties"
    assert langs["lib/util.jar"] is None
    snap = result.snapshot
    assert snap.file_count == len(result.files)
    analysed = [f for f in result.files if f.excluded_reason is None]
    assert snap.line_count == sum(f.line_count for f in analysed) == 4


def test_excluded_files_are_not_stored_analysed_files_are(
    project_dir: Path, tmp_path: Path
) -> None:
    result = run_ingest(project_dir, tmp_path / "store")
    tree = Path(result.snapshot.read_only_path)
    assert (tree / "db/schema.sql").is_file()
    assert not (tree / "lib/util.jar").exists()
    assert not (tree / "node_modules").exists()


@pytest.mark.rule("BR-IN-01")
def test_same_input_twice_gives_same_checksum_and_the_original_snapshot(
    project_dir: Path, tmp_path: Path
) -> None:
    store = tmp_path / "store"
    first = run_ingest(project_dir, store)
    second = run_ingest(project_dir, store, clock=later_clock)
    assert first.created and not second.created
    assert first.snapshot.checksum == second.snapshot.checksum
    assert first.snapshot.snapshot_id == "snap_" + first.snapshot.checksum[:16]
    assert second.snapshot.created_at == first.snapshot.created_at  # immutable
    assert [p.name for p in store.iterdir()] == [first.snapshot.snapshot_id]  # no staging left


def test_changed_input_is_a_new_snapshot(project_dir: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    first = run_ingest(project_dir, store)
    write(project_dir, "db/schema.sql", "CREATE TABLE orders (id BIGINT);\n")
    second = run_ingest(project_dir, store)
    assert first.snapshot.snapshot_id != second.snapshot.snapshot_id


def test_crlf_checkout_gives_the_same_snapshot(project_dir: Path, tmp_path: Path) -> None:
    first = run_ingest(project_dir, tmp_path / "a")
    write(project_dir, "db/schema.sql", "CREATE TABLE orders (id INT);\r\n")
    second = run_ingest(project_dir, tmp_path / "b")
    assert first.snapshot.checksum == second.snapshot.checksum  # assumption A5


def test_file_hash_matches_evidence_module(project_dir: Path, tmp_path: Path) -> None:
    result = run_ingest(project_dir, tmp_path / "store")
    sql = next(f for f in result.files if f.path == "db/schema.sql")
    text = (Path(result.snapshot.read_only_path) / "db/schema.sql").read_text()
    assert sql.content_hash == evidence.hash_text(text)


def test_encoding_is_recorded_per_file(project_dir: Path, tmp_path: Path) -> None:
    # OQ-7: legacy text is decoded once at ingest and the choice is stored on the File row.
    (project_dir / "legacy").mkdir()
    (project_dir / "legacy/Quotes.java").write_bytes(b"// \x93quoted\x94\nclass Quotes {}\n")
    (project_dir / "legacy/Odd.java").write_bytes(b"// caf\xe9 \x81\nclass Odd {}\n")
    result = run_ingest(project_dir, tmp_path / "store")
    enc = {f.path: f.encoding for f in result.files}
    assert enc["db/schema.sql"] == "utf-8"
    assert enc["legacy/Quotes.java"] == "cp1252"
    assert enc["legacy/Odd.java"] == "latin-1"
    assert enc["lib/util.jar"] is None  # excluded without text


@pytest.mark.rule("BR-P-05")
def test_stored_snapshot_is_read_only_on_disk(project_dir: Path, tmp_path: Path) -> None:
    result = run_ingest(project_dir, tmp_path / "store")
    top = Path(result.snapshot.read_only_path).parent
    for current, dirs, files in os.walk(top):
        for name in [*dirs, *files, "."]:
            mode = (Path(current) / name).stat().st_mode
            assert not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH), (current, name)


@pytest.mark.rule("BR-P-05")
@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permission bits; CI runs unprivileged")
def test_writing_into_a_stored_snapshot_raises(project_dir: Path, tmp_path: Path) -> None:
    result = run_ingest(project_dir, tmp_path / "store")
    tree = Path(result.snapshot.read_only_path)
    with pytest.raises(PermissionError):
        (tree / "db/schema.sql").write_text("tampered")
    with pytest.raises(PermissionError):
        (tree / "new.txt").write_text("new")


def test_delete_snapshot_removes_everything(project_dir: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    snap = run_ingest(project_dir, store).snapshot
    delete_snapshot(store, snap.snapshot_id)
    assert list(store.iterdir()) == []
    with pytest.raises(SnapshotNotFoundError):
        load_manifest(store, snap.snapshot_id)
    with pytest.raises(SnapshotNotFoundError):
        delete_snapshot(store, "../x")


def test_delete_makes_files_writable_first(
    project_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows cannot delete a read-only file, so every file must be writable before rmtree."""
    import shutil  # noqa: PLC0415

    store = tmp_path / "store"
    snap = run_ingest(project_dir, store).snapshot
    real_rmtree = shutil.rmtree
    seen: list[Path] = []

    def checked(path: Path) -> None:
        seen.extend(
            p for p in Path(path).rglob("*") if p.is_file() and not p.stat().st_mode & stat.S_IWUSR
        )
        real_rmtree(path)

    monkeypatch.setattr("services.api.ingest.store.shutil.rmtree", checked)
    delete_snapshot(store, snap.snapshot_id)
    assert seen == []
    assert list(store.iterdir()) == []


def test_manifest_round_trips(project_dir: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    result = run_ingest(project_dir, store)
    snapshot, files = load_manifest(store, result.snapshot.snapshot_id)
    assert snapshot == result.snapshot and files == result.files


# ---- archives -------------------------------------------------------------------------------


def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def make_tar(path: Path, members: dict[str, bytes], mode: str = "w:gz") -> Path:
    with tarfile.open(path, mode) as t:  # type: ignore[call-overload]
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return path


def test_zip_and_tar_give_the_same_snapshot_as_the_directory(
    project_dir: Path, tmp_path: Path
) -> None:
    members = {
        str(p.relative_to(project_dir).as_posix()): p.read_bytes()
        for p in sorted(project_dir.rglob("*"))
        if p.is_file()
    }
    from_dir = run_ingest(project_dir, tmp_path / "s1")
    from_zip = run_ingest(make_zip(tmp_path / "p.zip", members), tmp_path / "s2", kind="archive")
    from_tar = run_ingest(make_tar(tmp_path / "p.tgz", members), tmp_path / "s3", kind="archive")
    assert from_dir.snapshot.checksum == from_zip.snapshot.checksum == from_tar.snapshot.checksum
    archive_hash = hashlib.sha256((tmp_path / "p.zip").read_bytes()).hexdigest()
    assert from_zip.snapshot.source_ref == archive_hash  # BR-IN-01


@pytest.mark.parametrize("name", ["../evil.txt", "a/../../evil.txt", "/etc/passwd", "C:/x.txt"])
def test_path_traversal_in_archives_is_refused(name: str, tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "bad.zip", {"ok.txt": b"x", name: b"x"})
    with pytest.raises(UnsafeInputError):
        run_ingest(archive, tmp_path / "store", kind="archive")
    tarball = make_tar(tmp_path / "bad.tar", {name: b"x"}, mode="w")
    with pytest.raises(UnsafeInputError):
        run_ingest(tarball, tmp_path / "store", kind="archive")
    assert not any(p.name == "evil.txt" for p in tmp_path.rglob("*"))


def test_tar_symlink_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "link.tar"
    with tarfile.open(path, "w") as t:
        info = tarfile.TarInfo("link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        t.addfile(info)
    with pytest.raises(UnsafeInputError):
        run_ingest(path, tmp_path / "store", kind="archive")


def test_duplicate_archive_entries_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "dup.tar"
    with tarfile.open(path, "w") as t:
        for body in (b"one", b"two"):
            info = tarfile.TarInfo("a.txt")
            info.size = len(body)
            t.addfile(info, io.BytesIO(body))
    with pytest.raises(UnsafeInputError):
        run_ingest(path, tmp_path / "store", kind="archive")


def test_zip_bomb_is_stopped_by_the_byte_limit(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "bomb.zip", {"zeros.txt": b"0" * 5_000_000})
    assert archive.stat().st_size < 50_000  # compresses enormously
    with pytest.raises(SnapshotTooLargeError):
        run_ingest(
            archive,
            tmp_path / "store",
            kind="archive",
            limits=IngestLimits(max_snapshot_bytes=1_000_000),
        )
    assert list((tmp_path / "store").iterdir()) == []  # nothing left behind


def test_too_many_files_refused(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "many.zip", {f"f{i}.txt": b"x" for i in range(20)})
    with pytest.raises(SnapshotTooLargeError):
        run_ingest(archive, tmp_path / "store", kind="archive", limits=IngestLimits(max_files=10))
    root = tmp_path / "dir"
    for i in range(20):
        write(root, f"f{i}.txt", "x")
    with pytest.raises(SnapshotTooLargeError):
        run_ingest(root, tmp_path / "store", limits=IngestLimits(max_files=10))


def test_unknown_archive_and_missing_directory_refused(tmp_path: Path) -> None:
    junk = tmp_path / "junk.bin"
    junk.write_bytes(b"not an archive")
    with pytest.raises(UnsupportedSourceError):
        run_ingest(junk, tmp_path / "store", kind="archive")
    with pytest.raises(UnsupportedSourceError):
        run_ingest(tmp_path / "nope", tmp_path / "store")


def test_empty_input_refused(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    with pytest.raises(UnsupportedSourceError):
        run_ingest(tmp_path / "empty", tmp_path / "store")


# ---- directory safety -----------------------------------------------------------------------


def test_symlinks_are_not_followed_or_stored(project_dir: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("outside the project")
    os.symlink(outside, project_dir / "leak.txt")
    os.symlink(tmp_path, project_dir / "linkdir")
    result = run_ingest(project_dir, tmp_path / "store")
    assert "leak.txt" not in reasons(result)
    assert not any(p.startswith("linkdir") for p in reasons(result))
    assert any("symlink" in w for w in result.warnings)
    assert not list(Path(result.snapshot.read_only_path).rglob("secret.txt"))


def test_vcs_metadata_is_skipped(project_dir: Path, tmp_path: Path) -> None:
    write(project_dir, ".git/config", "[core]\n")
    assert not any(p.startswith(".git") for p in reasons(run_ingest(project_dir, tmp_path / "s")))


# ---- git ------------------------------------------------------------------------------------


@pytest.fixture
def repo(project_dir: Path) -> Path:
    git(project_dir, "init", "-q")
    write(project_dir, ".gitattributes", "db/schema.sql export-ignore\n")
    os.symlink("/etc/passwd", project_dir / "pw")
    git(project_dir, "add", "-A")
    git(project_dir, "commit", "-q", "-m", "init")
    return project_dir


def test_git_ref_ingest_uses_commit_hash_and_ignores_export_ignore(
    repo: Path, tmp_path: Path
) -> None:
    result = run_ingest(repo, tmp_path / "store", kind="git_ref", ref="HEAD")
    assert len(result.snapshot.source_ref) == 40  # commit hash (BR-IN-01)
    paths = reasons(result)
    assert "db/schema.sql" in paths  # git archive would have dropped it
    assert "pw" not in paths
    assert any("symlink" in w for w in result.warnings)


def test_git_snapshot_matches_directory_snapshot(repo: Path, tmp_path: Path) -> None:
    from_git = run_ingest(repo, tmp_path / "a", kind="git_ref", ref="HEAD")
    os.unlink(repo / "pw")
    from_dir = run_ingest(repo, tmp_path / "b")
    assert from_git.snapshot.checksum == from_dir.snapshot.checksum


@pytest.mark.parametrize("ref", ["--output=/tmp/x", "-h", "a b", "HEAD;ls", ""])
def test_hostile_git_refs_refused(ref: str, repo: Path, tmp_path: Path) -> None:
    with pytest.raises(UnsupportedSourceError):
        run_ingest(repo, tmp_path / "store", kind="git_ref", ref=ref)


def test_git_needs_a_repo_and_a_known_ref(project_dir: Path, repo: Path, tmp_path: Path) -> None:
    with pytest.raises(UnsupportedSourceError):
        run_ingest(repo, tmp_path / "s", kind="git_ref", ref="no-such-branch")
    with pytest.raises(UnsupportedSourceError):
        run_ingest(tmp_path, tmp_path / "s", kind="git_ref", ref="HEAD")
    with pytest.raises(UnsupportedSourceError):
        run_ingest(repo, tmp_path / "s", kind="git_ref")


# ---- paths ----------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "..", "../x", "a/../../x", "/abs", "C:/x", "a\x00b"])
def test_clean_relpath_refuses_unsafe_paths(bad: str) -> None:
    with pytest.raises(UnsafeInputError):
        clean_relpath(bad)


def test_clean_relpath_normalises() -> None:
    assert clean_relpath("a\\b/./c.java") == "a/b/c.java"


def test_resolve_inside_refuses_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside.txt").write_text("x")
    os.symlink(tmp_path / "outside.txt", root / "link.txt")
    assert resolve_inside(root, "ok.txt") == (root / "ok.txt").resolve()
    with pytest.raises(UnsafeInputError):
        resolve_inside(root, "link.txt")
    with pytest.raises(UnsafeInputError):
        resolve_inside(root, "../outside.txt")
