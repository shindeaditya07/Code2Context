# Snapshot Ingest

**Status:** Phase 1.5. **Rules:** BR-IN-01, BR-IN-02, BR-IN-03, BR-IN-04, BR-P-05. **Spec:** FR-1, section 20.

`ingest_snapshot(kind, path, project_id, store_root, clock, limits, ref)` in `services/api/ingest/`. It returns the `Snapshot` and one `File` row per input file, plus warnings. Writing those rows to the database is the API layer's job (later).

## Sources

| Kind | Input | `source_ref` (BR-IN-01) |
|---|---|---|
| `local_path` | A directory | Upload timestamp (injected clock) |
| `archive` | zip, tar, tar.gz | SHA-256 of the archive file |
| `git_ref` | A **local** repository and a ref | The resolved commit hash |

No network is used (BR-IN-02). Git is read with `git ls-tree` and `git cat-file`, with system and global config off. `git archive` is not used because it silently drops files marked `export-ignore`.

## What happens

1. Files stream into a private staging directory through one `Intake`, which enforces the limits and path rules for every source.
2. Each file is classified (BR-IN-03). Excluded files are listed in the manifest with a reason and are **not** copied into the store.
3. The checksum is SHA-256 over `path`, a NUL byte and the file's content hash, for every regular file in the input, sorted by path. `snapshot_id` is `snap_` plus the first 16 hex characters. Text hashes are CRLF-normalised, so a Windows checkout and a Linux checkout of the same commit give the same snapshot (assumption A5).
4. Staging is moved atomically to `<store>/<snapshot_id>/` and made read-only (`tree/` and `manifest.json`).
5. The same input again returns the stored snapshot unchanged, including its original `created_at`.

## Exclusion reasons (first match wins)

`too_large` (over `MAX_FILE_BYTES`), `binary` (known extension or a NUL byte), `vendored` (`node_modules`, `vendor`, `third_party`, `bower_components`), `generated` (`target`, `generated` directories or a "generated" or "do not edit" marker in the first 20 lines), `minified` (`.min.` in the name, or a line over 5,000 characters in `.js` and `.css`), `data_file` (`.csv`, `.tsv`, `.dat`, `.dump`, `.log`).

## Limits (BR-IN-04)

Total bytes (`MAX_SNAPSHOT_BYTES`, default 500 MiB), bytes per file (`MAX_FILE_BYTES`, 1 MiB) and file count (`MAX_SNAPSHOT_FILES`, 100,000). Archive entries are counted as they are read, not from the header, so a zip bomb stops at the byte limit. Over a limit the ingest fails with `SnapshotTooLargeError` and leaves nothing behind. There is no per-line limit yet; the spec's 500,000-line target is not enforced.

## Refused input

Absolute paths, `..`, NUL bytes, duplicate paths, links and special files inside archives, hostile git refs (anything not `[A-Za-z0-9._/@^~-]`, or starting with `-`). Symlinks in a directory or repository are not followed or stored; a warning counts them. `.git`, `.svn` and `.hg` directories are skipped (version-control history is out of v1 scope).

## Known limits

- Read-only is enforced with file permissions. A process running as root, or any other writer with permission, can still change files; the application never does. The test that tries a real write is skipped for root and runs in CI.
- On Windows, only the read-only file attribute applies; directory permissions are not enforced.
- Staging directories (`.staging-*`) left by a crash are not swept yet.
- Each file's decoding is chosen once (UTF-8 with BOM allowed, then cp1252, then Latin-1) and stored in `File.encoding`; readers use it and never re-detect (OQ-7). See OQ-8 (`file_count`) in `open-questions.md`.
