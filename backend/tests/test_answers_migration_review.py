"""Answers extend the deployed heartbeat revision without branching history."""

from time import time
from uuid import uuid4

from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.application import create_app
from app.database import build_engine, migration_config, migration_heads
from app.security import token_digest

HEARTBEAT_REVISION = "0004_desktop_heartbeat"
ANSWERS_REVISION = "0005_answers"
ANSWER_TABLES = {"answer_pairings", "answer_submissions", "answer_claim_windows"}


def snapshot(engine, browser_id, session_id):
    with engine.connect() as connection:
        browser = dict(
            connection.execute(
                text("SELECT * FROM browser_sessions WHERE id=:id"), {"id": browser_id}
            )
            .one()
            ._mapping
        )
        experience = dict(
            connection.execute(text("SELECT * FROM experiences WHERE id=:id"), {"id": session_id})
            .one()
            ._mapping
        )
        experience.pop("contract_version", None)
        slot = dict(connection.execute(text("SELECT * FROM vm_slots WHERE id=1")).one()._mapping)
    return browser, experience, slot


def test_populated_heartbeat_database_upgrades_and_roundtrips_without_losing_presence(settings):
    config = migration_config(settings)
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == [ANSWERS_REVISION]
    assert script.get_revision(ANSWERS_REVISION).down_revision == HEARTBEAT_REVISION
    command.upgrade(config, HEARTBEAT_REVISION)
    engine = build_engine(settings)
    browser_id, session_id, lease_id = (str(uuid4()) for _ in range(3))
    now = int(time())
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO browser_sessions (id,token_hash,csrf_token,created_at,expires_at) "
                    "VALUES (:id,:token,:csrf,:created,:expires)"
                ),
                {
                    "id": browser_id,
                    "token": token_digest("H" * 43),
                    "csrf": "a" * 64,
                    "created": now - 100,
                    "expires": now + 3600,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO experiences (id,browser_session_id,lease_id,scenario,status,"
                    "created_at,preparation_deadline,expires_at,disconnect_deadline,"
                    "last_heartbeat_at) "
                    "VALUES (:id,:browser,:lease,'incident-response','ACTIVE',:created,:preparing,"
                    ":expires,NULL,:heartbeat)"
                ),
                {
                    "id": session_id,
                    "browser": browser_id,
                    "lease": lease_id,
                    "created": now - 50,
                    "preparing": now + 10,
                    "expires": now + 1150,
                    "heartbeat": now - 13,
                },
            )
            connection.execute(
                text("UPDATE vm_slots SET state='ACTIVE',current_experience_id=:id WHERE id=1"),
                {"id": session_id},
            )
        original = snapshot(engine, browser_id, session_id)
        command.upgrade(config, "head")
        command.check(config)
        assert migration_heads(settings) == {ANSWERS_REVISION}
        assert snapshot(engine, browser_id, session_id) == original
        assert ANSWER_TABLES <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT contract_version FROM experiences WHERE id=:id"),
                    {"id": session_id},
                )
                is None
            )
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        command.downgrade(config, HEARTBEAT_REVISION)
        assert not ANSWER_TABLES & set(inspect(engine).get_table_names())
        assert snapshot(engine, browser_id, session_id) == original
        columns = {column["name"] for column in inspect(engine).get_columns("experiences")}
        assert "last_heartbeat_at" in columns
        assert "contract_version" not in columns
        command.upgrade(config, "head")
        command.check(config)
        assert snapshot(engine, browser_id, session_id) == original
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == ANSWERS_REVISION
            )
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()


def test_current_readiness_rejects_heartbeat_only_schema_until_explicit_upgrade(settings):
    configured = settings.model_copy(update={"public_origin": "https://testserver"})
    config = migration_config(configured)
    command.upgrade(config, HEARTBEAT_REVISION)
    with TestClient(create_app(configured), base_url="https://testserver") as client:
        assert client.get("/api/ready").status_code == 503
    engine = build_engine(configured)
    try:
        assert not ANSWER_TABLES & set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == HEARTBEAT_REVISION
            )
        command.upgrade(config, "head")
        with TestClient(create_app(configured), base_url="https://testserver") as client:
            ready = client.get("/api/ready")
            assert ready.status_code == 200
            assert ready.json()["database"] == "ready"
    finally:
        engine.dispose()
