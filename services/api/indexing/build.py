"""Build the chunks of one snapshot (build-plan 2.2). No database access here.

For every analysed file: read it from the read-only store, decode it with the encoding stored at
ingest (OQ-7), chunk it, mask the chunk text, embed the masked text. Masking happens before the text
is embedded or stored (BR-SEC-01); `content_hash` stays the hash of the unmasked line range, because
evidence is verified against the snapshot, not against the index.
"""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from services.api.findings import evidence
from services.api.ingest.paths import resolve_inside
from services.api.masking import mask_text
from services.api.models.runs import MaskingEvent
from services.api.models.snapshot import Chunk, File

from .chunker import chunk_file
from .embedder import Embedder
from .errors import SourceReadError


@dataclass(frozen=True)
class IndexBuild:
    chunks: tuple[Chunk, ...]
    masking: tuple[MaskingEvent, ...]  # type and count over the whole snapshot, never values


async def build_chunks(
    root: Path,
    snapshot_id: str,
    files: Sequence[File],
    embedder: Embedder,
    *,
    new_id: Callable[[], UUID] = uuid4,
) -> IndexBuild:
    """Chunk, mask and embed every analysed file. Any failure raises; there is no partial result."""
    drafts: list[tuple[str, str, int, int, str | None, str, str]] = []
    counts: Counter[str] = Counter()
    for f in sorted(files, key=lambda f: f.path):
        if f.excluded_reason is not None:
            continue
        for d in chunk_file(f.path, _read(root, f), f.language):
            masked = mask_text(d.text)  # BR-SEC-01: before embedding and storage
            for e in masked.events:
                counts[e.type] += e.count
            drafts.append(
                (f.path, d.kind, d.start_line, d.end_line, d.symbol, d.content_hash, masked.text)
            )
    vectors = await embedder.embed([d[6] for d in drafts])
    chunks = tuple(
        Chunk(
            chunk_id=new_id(),
            snapshot_id=snapshot_id,
            file_path=path,
            kind=kind,
            symbol=symbol,
            start_line=start,
            end_line=end,
            content_hash=content_hash,
            text=text,
            embedding=vector,
        )
        for (path, kind, start, end, symbol, content_hash, text), vector in zip(
            drafts, vectors, strict=True
        )
    )
    masking = tuple(MaskingEvent(type=t, count=n) for t, n in sorted(counts.items()))
    return IndexBuild(chunks=chunks, masking=masking)


def _read(root: Path, f: File) -> str:
    if f.encoding is None:
        raise SourceReadError(f"{f.path}: analysed file has no stored encoding")
    try:
        data = resolve_inside(root, f.path).read_bytes()
        text = evidence.decode_source(data, f.encoding)
    except (OSError, UnicodeDecodeError) as exc:
        raise SourceReadError(f"{f.path}: cannot read as {f.encoding}") from exc
    # The snapshot is immutable: a file that no longer hashes as recorded is a corrupted store.
    if evidence.hash_text(text) != f.content_hash:
        raise SourceReadError(f"{f.path}: content does not match the recorded hash")
    return text
