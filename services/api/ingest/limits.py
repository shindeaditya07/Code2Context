"""Input limits (AGENTS.md section 3, BR-IN-04). Rejected early, never truncated silently."""

from dataclasses import dataclass


@dataclass(frozen=True)
class IngestLimits:
    max_snapshot_bytes: int = 500 * 1024 * 1024
    max_file_bytes: int = 1024 * 1024  # larger files are excluded as too_large, not stored
    max_files: int = 100_000
