"""Typed settings. The only module allowed to read environment variables (AGENTS.md section 3)."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process configuration. Names match docs/branching-and-environments.md section 6."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["local", "ci", "staging", "nonprod", "production"] = "local"
    database_url: str = Field(min_length=1)
    egress_mode: Literal["hosted", "none"] = "hosted"
    # Snapshot store and ingest limits (BR-IN-04, AGENTS.md section 3: reject early)
    snapshot_store_path: Path = Path("./data/snapshots")
    max_snapshot_bytes: int = Field(default=500 * 1024 * 1024, gt=0)
    max_file_bytes: int = Field(default=1024 * 1024, gt=0)
    max_snapshot_files: int = Field(default=100_000, gt=0)
