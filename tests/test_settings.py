import pytest
from pydantic import ValidationError

from services.api.settings import Settings


def test_missing_database_url_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_ingest_limits_have_safe_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/x")
    settings = Settings(_env_file=None)
    assert settings.max_file_bytes < settings.max_snapshot_bytes
    monkeypatch.setenv("MAX_FILE_BYTES", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_loads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/x")
    assert Settings(_env_file=None).egress_mode == "hosted"
