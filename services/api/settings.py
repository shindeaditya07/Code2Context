"""Typed settings. The only module allowed to read environment variables (AGENTS.md section 3)."""

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process configuration. Names match docs/branching-and-environments.md section 6."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["local", "ci", "staging", "nonprod", "production"] = "local"
    database_url: str = Field(min_length=1)
    egress_mode: Literal["hosted", "none"] = "hosted"
