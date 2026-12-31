"""Read-only production configuration and schema checks; never start the API or VM."""

import sqlite3
import sys
from contextlib import closing

from pydantic import ValidationError
from pydantic_settings import SettingsError

from app.config import Settings
from app.database import migration_heads
from app.models import Base

SCHEMA_FAILURE = (
    "SCHEMA_NOT_READY: Stop the backend, back up its database, and run "
    "alembic upgrade head before checking again."
)
SCHEMA_STRUCTURE_FAILURE = (
    "SCHEMA_INCOMPLETE: Required model tables or columns are missing. Keep the backend "
    "stopped and investigate migration history or restore a verified database; "
    "do not stamp a revision to bypass this check."
)


def check_deployment(settings: Settings) -> list[str]:
    """Return fixed failures without changing database files or contacting services."""
    failures = []
    if settings.app_env != "production":
        failures.append("APP_ENV: Set APP_ENV=production for the deployed backend.")
    if not settings.lifecycle_enabled:
        failures.append(
            "LIFECYCLE_ENABLED: Set true only after the fixed VM and host agent are prepared."
        )
    if settings.api_docs_enabled:
        failures.append("API_DOCS_ENABLED: Set false for the public deployment.")
    if not settings.database_path.is_absolute():
        failures.append("DATABASE_PATH: Use a resolved absolute path for the persistent database.")
    if failures:
        return failures

    try:
        if not settings.database_path.is_file():
            return [
                "DATABASE_MISSING: Confirm DATABASE_PATH and initialize it with "
                "alembic upgrade head during stopped-service maintenance."
            ]
        # SQLite mode=ro can still create WAL/shared-memory sidecars. Refuse
        # journaled or WAL-mode files before connecting instead of repairing,
        # checkpointing, or using immutable mode (which could ignore live data).
        if any(
            settings.database_path.with_name(settings.database_path.name + suffix).exists()
            for suffix in ("-journal", "-wal", "-shm")
        ):
            return [
                "DATABASE_JOURNAL_PRESENT: Stop all database users and have the operator "
                "inspect database journals before checking again. No cleanup was attempted."
            ]
        with settings.database_path.open("rb") as database_file:
            header = database_file.read(20)
        if header[:16] == b"SQLite format 3\x00" and header[18:20] != b"\x01\x01":
            return [
                "DATABASE_JOURNAL_MODE: This no-write check requires SQLite rollback journal "
                "mode. Have the operator review WAL mode with all database users stopped."
            ]
        expected_heads = migration_heads(settings)
        if not expected_heads:
            return ["MIGRATIONS_UNAVAILABLE: Restore the migration files from the release commit."]
        # URI escaping handles spaces, Unicode, percent signs and query characters.
        # mode=ro refuses a missing database even if it disappears after is_file().
        with closing(
            sqlite3.connect(settings.database_path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as connection:
            connection.execute("BEGIN")
            tables = {
                row[0]
                for row in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            if "alembic_version" not in tables:
                return [SCHEMA_FAILURE]
            current_heads = {
                row[0] for row in connection.execute("SELECT version_num FROM alembic_version")
            }
            if current_heads != expected_heads:
                return [SCHEMA_FAILURE]
            expected_tables = {table.name: table for table in Base.metadata.tables.values()}
            if not expected_tables.keys() <= tables:
                return [SCHEMA_STRUCTURE_FAILURE]
            for name, table in expected_tables.items():
                actual_columns = {
                    row[0]
                    for row in connection.execute("SELECT name FROM pragma_table_info(?)", (name,))
                }
                if not {column.name for column in table.columns} <= actual_columns:
                    return [SCHEMA_STRUCTURE_FAILURE]
            if connection.execute("SELECT id FROM vm_slots WHERE id=1").fetchone() != (1,):
                return [
                    "VM_SLOT_MISSING: Restore a verified database or investigate migrations "
                    "with the backend stopped; do not mark the VM READY manually."
                ]
    except sqlite3.Error, OSError, ValueError:
        return [
            "DATABASE_UNREADABLE: Check the database file, schema and read permissions "
            "with the backend stopped. No repair was attempted."
        ]
    except Exception:
        # Alembic can report local paths or revision contents in exception messages.
        return ["MIGRATIONS_UNAVAILABLE: Verify the release migration files and dependencies."]
    return []


def main() -> int:
    try:
        settings = Settings()
    except ValidationError as error:
        # Never render a Pydantic exception, input, context, or unrecognized key.
        known_fields = {
            item["loc"][0].upper()
            for item in error.errors(include_input=False, include_context=False, include_url=False)
            if item["loc"] and item["loc"][0] in Settings.model_fields
        }
        hint = ", ".join(sorted(known_fields)) or (
            "HTTPS PUBLIC_ORIGIN, COOKIE_SECURE=true, ORIGIN_SHARED_SECRET, "
            "HOST_AGENT_TOKEN and fixed private endpoints"
        )
        print(f"FAIL SETTINGS_INVALID: Check {hint} in the environment and backend/.env.")
        return 1
    except SettingsError, OSError, ValueError:
        print("FAIL SETTINGS_UNREADABLE: Check environment values and backend/.env permissions.")
        return 1
    failures = check_deployment(settings)
    if failures:
        for failure in failures:
            print(f"FAIL {failure}")
        return 1
    print(
        "PASS Production configuration, migration head, required tables/columns and VM slot checks."
    )
    print("Types and constraints are not verified here; run alembic check and review migrations.")
    print("No VM, host agent or public network was contacted; HTTPS/WSS and VM checks remain.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
