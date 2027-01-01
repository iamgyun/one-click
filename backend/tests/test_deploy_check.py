import os
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command

from app import deploy_check
from app.config import BACKEND_DIR, Settings
from app.database import migration_config, migration_heads
from app.host_agent import HostAgentClient

SYNTHETIC_SECRET = "synthetic-deployment-secret-at-least-32-characters"


@pytest.fixture
def production_settings(tmp_path):
    return Settings(
        _env_file=None,
        app_env="production",
        public_origin="https://play.example.com",
        cookie_secure=True,
        origin_shared_secret=SYNTHETIC_SECRET,
        lifecycle_enabled=True,
        host_agent_token=SYNTHETIC_SECRET,
        api_docs_enabled=False,
        database_path=tmp_path / "private % # 한글" / "oneclick.sqlite3",
    )


def snapshot(directory):
    return {
        path.relative_to(directory): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_success_does_not_write_or_contact_network_or_host(production_settings, monkeypatch):
    command.upgrade(migration_config(production_settings), "head")
    directory = production_settings.database_path.parent
    before = snapshot(directory)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Deployment check must not start services or contact a host")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(HostAgentClient, "__init__", forbidden)
    monkeypatch.setattr(command, "upgrade", forbidden)
    assert deploy_check.check_deployment(production_settings) == []
    assert snapshot(directory) == before


def test_database_is_opened_in_sqlite_read_only_mode(production_settings, monkeypatch):
    command.upgrade(migration_config(production_settings), "head")
    connect = sqlite3.connect
    attempted = []

    def assert_read_only(*args, **kwargs):
        connection = connect(*args, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("CREATE TABLE must_not_exist (id INTEGER)")
        attempted.append(True)
        return connection

    monkeypatch.setattr(deploy_check.sqlite3, "connect", assert_read_only)
    assert deploy_check.check_deployment(production_settings) == []
    assert attempted == [True]


def test_missing_database_does_not_create_directory_or_file(production_settings):
    assert "DATABASE_MISSING" in deploy_check.check_deployment(production_settings)[0]
    assert not production_settings.database_path.parent.exists()


def test_wal_mode_is_rejected_before_sqlite_can_create_sidecars(production_settings, monkeypatch):
    command.upgrade(migration_config(production_settings), "head")
    connection = sqlite3.connect(production_settings.database_path)
    try:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    finally:
        connection.close()
    before = snapshot(production_settings.database_path.parent)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Even read-only SQLite could create WAL sidecars")

    monkeypatch.setattr(sqlite3, "connect", forbidden)
    assert "DATABASE_JOURNAL_MODE" in deploy_check.check_deployment(production_settings)[0]
    assert snapshot(production_settings.database_path.parent) == before


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_journal_files_are_never_repaired_or_removed(production_settings, suffix):
    command.upgrade(migration_config(production_settings), "head")
    path = production_settings.database_path
    path.with_name(path.name + suffix).write_bytes(b"synthetic-journal")
    before = snapshot(path.parent)
    assert "DATABASE_JOURNAL_PRESENT" in deploy_check.check_deployment(production_settings)[0]
    assert snapshot(path.parent) == before


@pytest.mark.parametrize("state", ["empty", "stale", "missing_slot", "corrupt"])
def test_unready_database_is_rejected_without_modification(production_settings, state):
    path = production_settings.database_path
    if state in {"stale", "missing_slot"}:
        command.upgrade(migration_config(production_settings), "head")
        with sqlite3.connect(path) as connection:
            if state == "stale":
                connection.execute("UPDATE alembic_version SET version_num='old-private-revision'")
            else:
                connection.execute("DELETE FROM vm_slots")
    else:
        path.parent.mkdir(parents=True)
        path.write_bytes(b"not sqlite" if state == "corrupt" else b"")
    before = snapshot(path.parent)
    failures = deploy_check.check_deployment(production_settings)
    assert failures
    assert str(path) not in str(failures)
    assert "old-private-revision" not in str(failures)
    assert snapshot(path.parent) == before


def test_expected_schema_comes_from_current_migration_files(production_settings):
    command.upgrade(migration_config(production_settings), "head")
    with sqlite3.connect(production_settings.database_path) as connection:
        assert {
            row[0] for row in connection.execute("SELECT version_num FROM alembic_version")
        } == migration_heads(production_settings)
    assert deploy_check.check_deployment(production_settings) == []


@pytest.mark.parametrize(
    "mutation",
    [
        "DROP TABLE answer_claim_windows",
        "ALTER TABLE experiences DROP COLUMN contract_version",
    ],
)
def test_current_revision_does_not_hide_missing_model_structure(production_settings, mutation):
    command.upgrade(migration_config(production_settings), "head")
    with sqlite3.connect(production_settings.database_path) as connection:
        connection.execute(mutation)
        assert {
            row[0] for row in connection.execute("SELECT version_num FROM alembic_version")
        } == migration_heads(production_settings)
    before = snapshot(production_settings.database_path.parent)
    assert deploy_check.check_deployment(production_settings) == [
        deploy_check.SCHEMA_STRUCTURE_FAILURE
    ]
    assert snapshot(production_settings.database_path.parent) == before


@pytest.mark.parametrize(
    ("field", "value", "failure"),
    [
        ("app_env", "development", "APP_ENV"),
        ("lifecycle_enabled", False, "LIFECYCLE_ENABLED"),
        ("api_docs_enabled", True, "API_DOCS_ENABLED"),
        ("database_path", Path("unresolved.sqlite3"), "DATABASE_PATH"),
    ],
)
def test_production_requirements_fail_before_opening_database(
    production_settings, monkeypatch, field, value, failure
):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Invalid deployment configuration must not open a database")

    monkeypatch.setattr(sqlite3, "connect", forbidden)
    configured = production_settings.model_copy(update={field: value})
    assert failure in deploy_check.check_deployment(configured)[0]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("APP_ENV", "private-invalid-input-sentinel"),
        ("ORIGIN_SHARED_SECRET", "private-invalid-input-sentinel\n"),
        ("UNRECOGNIZED_PRIVATE_KEY", "private-invalid-input-sentinel"),
    ],
)
def test_cli_redacts_invalid_settings(tmp_path, monkeypatch, capsys, name, value):
    dotenv = tmp_path / ".env"
    dotenv.write_text(f'{name}="{value}"\n', encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "env_file", dotenv)
    assert deploy_check.main() == 1
    output = capsys.readouterr().out
    assert "FAIL SETTINGS_INVALID" in output
    assert "private-invalid-input-sentinel" not in output
    assert "UNRECOGNIZED_PRIVATE_KEY" not in output
    assert str(dotenv) not in output


def test_cli_reports_success_without_config_values(production_settings, monkeypatch, capsys):
    command.upgrade(migration_config(production_settings), "head")
    monkeypatch.setattr(deploy_check, "Settings", lambda: production_settings)
    assert deploy_check.main() == 0
    output = capsys.readouterr().out
    assert "PASS Production configuration" in output
    assert "No VM, host agent or public network was contacted" in output
    assert SYNTHETIC_SECRET not in output
    assert str(production_settings.database_path) not in output


def test_module_entrypoint_never_imports_api_or_starts_services(production_settings):
    command.upgrade(migration_config(production_settings), "head")
    before = snapshot(production_settings.database_path.parent)
    script = """
import builtins
import runpy
import socket

original_import = builtins.__import__
def guarded_import(name, *args, **kwargs):
    if name in {"app.main", "app.application"}:
        raise AssertionError("Deployment check must not import the API")
    return original_import(name, *args, **kwargs)
builtins.__import__ = guarded_import
def forbidden(*args, **kwargs):
    raise AssertionError("Deployment check must not contact services")
from app.config import Settings
Settings.model_config["env_file"] = None
from app.host_agent import HostAgentClient
HostAgentClient.__init__ = forbidden
socket.socket = forbidden
socket.create_connection = forbidden
runpy.run_module("app.deploy_check", run_name="__main__")
"""
    environment = {
        **os.environ,
        "APP_ENV": "production",
        "PUBLIC_ORIGIN": "https://play.example.com",
        "COOKIE_SECURE": "true",
        "ORIGIN_SHARED_SECRET": SYNTHETIC_SECRET,
        "LIFECYCLE_ENABLED": "true",
        "HOST_AGENT_TOKEN": SYNTHETIC_SECRET,
        "API_DOCS_ENABLED": "false",
        "DATABASE_PATH": str(production_settings.database_path),
    }
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "PASS Production configuration" in result.stdout
    assert SYNTHETIC_SECRET not in result.stdout + result.stderr
    assert snapshot(production_settings.database_path.parent) == before
