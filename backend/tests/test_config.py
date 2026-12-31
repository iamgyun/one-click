import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import BACKEND_DIR, Settings


def test_environment_overrides_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("APP_ENV=development\nAPI_DOCS_ENABLED=false\n", encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    settings = Settings(_env_file=dotenv)
    assert settings.app_env == "test"
    assert settings.api_docs_enabled is False


def test_relative_database_path_is_independent_of_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, database_path="var/example.sqlite3")
    assert settings.database_path == BACKEND_DIR / "var" / "example.sqlite3"
    assert not (tmp_path / "var").exists()


def test_invalid_environment_and_ephemeral_database_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="typo")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_path=":memory:")


def test_active_lease_duration_is_twenty_minutes_by_default() -> None:
    settings = Settings(_env_file=None)
    assert settings.session_duration_seconds == 1200
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_duration_seconds=59)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_duration_seconds=7201)


def test_production_requires_edge_secret_without_changing_development_default() -> None:
    assert Settings(_env_file=None).origin_shared_secret.get_secret_value() == ""
    with pytest.raises(ValidationError, match="Production requires ORIGIN_SHARED_SECRET"):
        Settings(_env_file=None, app_env="production", public_origin="https://play.example.com")
    configured = Settings(
        _env_file=None,
        app_env="production",
        public_origin="https://play.example.com",
        origin_shared_secret="synthetic-edge-secret-at-least-32-characters",
    )
    assert configured.app_env == "production"


def test_heartbeat_timeout_allows_scheduling_margin_independent_of_short_grace() -> None:
    for grace in (10, 15, 60):
        settings = Settings(_env_file=None, reconnect_grace_seconds=grace)
        assert settings.heartbeat_timeout_seconds == 60
    with pytest.raises(ValidationError):
        Settings(_env_file=None, heartbeat_timeout_seconds=44)


@pytest.mark.parametrize("source", ["environment", "dotenv"])
def test_invalid_settings_do_not_print_values(
    source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentinel = "private-config-sentinel"
    if source == "environment":
        monkeypatch.setenv("APP_ENV", sentinel)
        dotenv = None
    else:
        dotenv = tmp_path / ".env"
        dotenv.write_text(f"UNKNOWN_API_KEY={sentinel}\n", encoding="utf-8")
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=dotenv)
    assert sentinel not in str(error.value)


def test_importing_factory_does_not_load_runtime_settings(tmp_path: Path) -> None:
    database = tmp_path / "must-not-be-created.sqlite3"
    environment = {
        **os.environ,
        "APP_ENV": "private-invalid-environment",
        "DATABASE_PATH": str(database),
        "API_DOCS_ENABLED": "invalid-boolean",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.application import create_app; assert callable(create_app)",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not database.exists()
