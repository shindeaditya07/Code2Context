from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import pytest

from services.api.findings import evidence
from services.api.indexing import SourceReadError, build_chunks
from services.api.indexing.embedder import LLMEmbedder
from services.api.ingest import ingest_snapshot
from services.api.llm.fake import FakeLLMClient
from tests.aio import sync
from tests.ingest.conftest import PROJECT, fixed_clock, write

PLANTED_KEY = "AKIA" + "IOSFODNN7EXAMPLE"  # split so the repository scanner does not flag the test


def embedder() -> LLMEmbedder:
    return LLMEmbedder(FakeLLMClient(embed_dimensions=768), model="fake", dimensions=768)


def ids() -> Callable[[], UUID]:
    n = iter(range(1, 10_000))
    return lambda: UUID(int=next(n))


def ingest(project: Path, store: Path):  # type: ignore[no-untyped-def]
    return ingest_snapshot(
        kind="local_path", path=project, project_id=PROJECT, store_root=store, clock=fixed_clock
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    write(
        root,
        "src/A.java",
        f'class A {{\n  String key = "{PLANTED_KEY}";\n  void m() {{ int x = 1; }}\n}}\n',
    )
    write(root, "db/s.sql", "CREATE TABLE t (id INT);\n")
    write(root, "lib/x.jar", b"PK\x03\x04\x00binary")
    return root


@sync
async def test_builds_masked_embedded_chunks_for_analysed_files_only(
    project: Path, tmp_path: Path
) -> None:
    result = ingest(project, tmp_path / "store")
    built = await build_chunks(
        Path(result.snapshot.read_only_path),
        result.snapshot.snapshot_id,
        result.files,
        embedder(),
        new_id=ids(),
    )
    paths = {c.file_path for c in built.chunks}
    assert paths == {"src/A.java", "db/s.sql"}  # the jar is excluded
    assert all(len(c.embedding) == 768 for c in built.chunks)
    assert all(c.snapshot_id == result.snapshot.snapshot_id for c in built.chunks)


@pytest.mark.rule("BR-SEC-01")
@sync
async def test_secret_never_reaches_chunk_text_or_the_embedder(
    project: Path, tmp_path: Path
) -> None:
    result = ingest(project, tmp_path / "store")
    fake = FakeLLMClient(embed_dimensions=768)
    built = await build_chunks(
        Path(result.snapshot.read_only_path),
        result.snapshot.snapshot_id,
        result.files,
        LLMEmbedder(fake, model="fake", dimensions=768),
    )
    assert all(PLANTED_KEY not in c.text for c in built.chunks)
    assert any("[MASKED:" in c.text for c in built.chunks)
    assert all(PLANTED_KEY not in t for batch in fake.embed_requests for t in batch)
    assert built.masking and all(e.count > 0 for e in built.masking)
    assert PLANTED_KEY not in repr(built.masking)  # counts and types only


@sync
async def test_hash_is_of_the_unmasked_range_so_evidence_still_verifies(
    project: Path, tmp_path: Path
) -> None:
    result = ingest(project, tmp_path / "store")
    root = Path(result.snapshot.read_only_path)
    built = await build_chunks(root, result.snapshot.snapshot_id, result.files, embedder())
    source = (root / "src/A.java").read_text()
    for c in built.chunks:
        if c.file_path == "src/A.java":
            assert c.content_hash == evidence.hash_range(source, c.start_line, c.end_line)


@sync
async def test_same_snapshot_builds_the_same_chunks(project: Path, tmp_path: Path) -> None:
    result = ingest(project, tmp_path / "store")
    root = Path(result.snapshot.read_only_path)
    a = await build_chunks(
        root, result.snapshot.snapshot_id, result.files, embedder(), new_id=ids()
    )
    b = await build_chunks(
        root, result.snapshot.snapshot_id, result.files, embedder(), new_id=ids()
    )
    assert a == b


@sync
async def test_missing_encoding_fails_closed(project: Path, tmp_path: Path) -> None:
    result = ingest(project, tmp_path / "store")
    files = tuple(f.model_copy(update={"encoding": None}) for f in result.files)
    with pytest.raises(SourceReadError, match="encoding"):
        await build_chunks(
            Path(result.snapshot.read_only_path), result.snapshot.snapshot_id, files, embedder()
        )


@sync
async def test_file_that_no_longer_matches_its_hash_fails_closed(
    project: Path, tmp_path: Path
) -> None:
    result = ingest(project, tmp_path / "store")
    files = tuple(
        f.model_copy(update={"content_hash": "sha256:" + "0" * 64}) if f.path == "db/s.sql" else f
        for f in result.files
    )
    with pytest.raises(SourceReadError, match="hash"):
        await build_chunks(
            Path(result.snapshot.read_only_path), result.snapshot.snapshot_id, files, embedder()
        )


@sync
async def test_unreadable_file_fails_closed(project: Path, tmp_path: Path) -> None:
    result = ingest(project, tmp_path / "store")
    files = tuple(
        f.model_copy(update={"path": "src/Gone.java"}) if f.path == "src/A.java" else f
        for f in result.files
    )
    with pytest.raises(SourceReadError):
        await build_chunks(
            Path(result.snapshot.read_only_path), result.snapshot.snapshot_id, files, embedder()
        )
