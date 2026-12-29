"""Typed settings. The only module allowed to read environment variables (AGENTS.md section 3)."""

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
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
    # LLM and embeddings (ADR 0003). Prices are INR per one million tokens and live only here.
    llm_provider: str = "gemini"
    llm_model: str = "gemini-3.5-flash"
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None  # openai_compat only (Ollama, vLLM, ...)
    llm_temperature: float = Field(default=0.2, ge=0, le=2)
    llm_timeout_seconds: float = Field(default=120.0, gt=0)
    # Provider retries (AGENTS.md 4.5). The defaults fail fast; a long evaluation against a hosted
    # model under load (503/504) wants more attempts and longer waits.
    llm_max_attempts: int = Field(default=3, ge=1, le=10)
    llm_retry_base_delay_seconds: float = Field(default=1.0, gt=0)
    llm_retry_max_delay_seconds: float = Field(default=20.0, gt=0)
    llm_input_price_inr_per_1m: Decimal = Field(default=Decimal(0), ge=0)
    llm_output_price_inr_per_1m: Decimal = Field(default=Decimal(0), ge=0)
    embed_provider: str = "gemini"
    embed_base_url: str | None = None
    embed_api_key: SecretStr | None = None  # defaults to llm_api_key
    embed_model: str = "gemini-embedding-001"
    embed_dimensions: int = Field(default=768, gt=0)  # OQ-4: must match chunk.embedding
    embed_price_inr_per_1m: Decimal = Field(default=Decimal(0), ge=0)
