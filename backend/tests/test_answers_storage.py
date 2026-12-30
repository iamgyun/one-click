"""Populated migration and bounded credential/result retention regressions."""

import asyncio
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session
from test_answers_api import ANSWERS, CLAIM, PAIRINGS, VERSION, assert_error
from test_answers_api import answers_client as answers_client
from test_lifecycle_api import ORIGIN, end

from app import answers_maintenance, answers_service
from app.application import create_app
from app.database import build_engine, migration_config
from app.models import AnswerClaimWindow, AnswerPairing, AnswerSubmission, Experience, VmSlot
from app.security import token_digest
from app.session_service import write_session


def test_populated_legacy_migration_roundtrip_preserves_state_and_pins_only_new_starts(settings):
    configured = settings.model_copy(update={"public_origin": ORIGIN})
    config = migration_config(configured)
    command.upgrade(config, "0003_lifecycle")
    engine = build_engine(configured)
    browser_id, session_id, lease_id = (str(uuid4()) for _ in range(3))
    now, cookie, csrf = int(time()), "L" * 43, "a" * 64
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO browser_sessions (id,token_hash,csrf_token,created_at,expires_at) "
                    "VALUES (:id,:token,:csrf,:now,:expires)"
                ),
                {
                    "id": browser_id,
                    "token": token_digest(cookie),
                    "csrf": csrf,
                    "now": now,
                    "expires": now + 3600,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO experiences (id,browser_session_id,lease_id,scenario,status,"
                    "created_at,preparation_deadline,expires_at,disconnect_deadline) "
                    "VALUES (:id,:browser,:lease,'incident-response','ACTIVE',"
                    ":now,:preparing,:expires,NULL)"
                ),
                {
                    "id": session_id,
                    "browser": browser_id,
                    "lease": lease_id,
                    "now": now,
                    "preparing": now + 60,
                    "expires": now + 1200,
                },
            )
            connection.execute(
                text("UPDATE vm_slots SET state='ACTIVE',current_experience_id=:id WHERE id=1"),
                {"id": session_id},
            )
        command.upgrade(config, "head")
        command.check(config)
        with Session(engine) as db:
            row = db.get(Experience, session_id)
            assert row.contract_version is None
            assert (row.status, row.lease_id, row.expires_at) == ("ACTIVE", lease_id, now + 1200)
            assert db.get(VmSlot, 1).current_experience_id == session_id
        command.downgrade(config, "0003_lifecycle")
        assert "answer_pairings" not in inspect(engine).get_table_names()
        assert "contract_version" not in {
            column["name"] for column in inspect(engine).get_columns("experiences")
        }
        command.upgrade(config, "head")
        command.check(config)
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
            assert (
                connection.scalar(
                    text("SELECT contract_version FROM experiences WHERE id=:id"),
                    {"id": session_id},
                )
                is None
            )

        app = create_app(configured)
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": f"oneclick_session={cookie}"}
        with TestClient(app, base_url=ORIGIN) as client:
            assert_error(
                client.post(
                    PAIRINGS,
                    headers=headers,
                    json={
                        "session_id": session_id,
                        "lease_id": lease_id,
                        "contract_version": VERSION,
                    },
                ),
                409,
                "CONTRACT_NOT_PINNED",
            )
            with Session(app.state.engine) as db, db.begin():
                db.get(Experience, session_id).status = "ENDED"
                slot = db.get(VmSlot, 1)
                slot.state, slot.current_experience_id = "READY", None
            started = client.post(
                "/api/session/start",
                headers={**headers, "Idempotency-Key": "new-versioned-start"},
                json={"scenario": "incident-response"},
            )
            assert started.status_code == 202, started.text
            new_id = started.json()["session"]["session_id"]
            assert new_id != session_id
            with Session(app.state.engine) as db:
                assert db.get(Experience, new_id).contract_version == VERSION
                assert db.get(Experience, session_id).contract_version is None
    finally:
        engine.dispose()


def test_downgrade_with_populated_answer_foreign_keys_can_upgrade_again(answers_client):
    api = answers_client
    with write_session(api.engine) as db:
        db.get(Experience, api.session_id).last_heartbeat_at = api.clock[0]
    assert api.submit(api.token()).status_code == 201
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerSubmission)) is not None
        assert db.scalar(select(AnswerPairing)) is not None
        assert db.scalar(select(AnswerClaimWindow)) is not None
    config = migration_config(api.settings)
    command.downgrade(config, "0004_desktop_heartbeat")
    tables = set(inspect(api.engine).get_table_names())
    assert not {"answer_pairings", "answer_submissions", "answer_claim_windows"} & tables
    with api.engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT last_heartbeat_at FROM experiences WHERE id=:id"),
                {"id": api.session_id},
            )
            == api.clock[0]
        )
    command.upgrade(config, "head")
    command.check(config)
    with Session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        assert row.status == "ACTIVE"
        assert row.contract_version is None
        assert row.last_heartbeat_at == api.clock[0]
        assert db.get(VmSlot, 1).current_experience_id == api.session_id
        assert db.scalar(select(AnswerSubmission)) is None
    with api.engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []


def test_cleanup_erases_receipt_token_at_120_seconds_but_retains_owner_score_until_expiry(
    answers_client,
):
    api = answers_client
    token = api.token()
    created = api.submit(token)
    assert created.status_code == 201
    assert end(api.client, api.headers, api.lease_id).status_code == 202
    with Session(api.engine) as db:
        submission = db.scalar(select(AnswerSubmission))
        retained_until = submission.expires_at
        pairing_id = submission.pairing_id
    api.clock[0] += 119
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    assert api.submit(token).json() == created.json()
    with Session(api.engine) as db:
        pairing = db.get(AnswerPairing, pairing_id)
        assert pairing.code_hash is None
        assert pairing.token_hash == token_digest(token)
    api.clock[0] += 1
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    with Session(api.engine) as db:
        assert db.get(AnswerPairing, pairing_id).token_hash is None
        assert db.scalar(select(AnswerSubmission)).receipt == created.json()["submission"]
    assert_error(api.submit(token), 401, "SUBMISSION_AUTH_REQUIRED")
    lookup = api.client.get(ANSWERS, headers=api.headers, params={"session_id": api.session_id})
    assert lookup.status_code == 200
    assert lookup.json() == created.json()
    api.clock[0] = retained_until
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerSubmission)) is None
        assert db.get(AnswerPairing, pairing_id) is None


def test_receipt_minimum_survives_early_browser_expiry_then_is_fully_deleted(answers_client):
    from app.models import BrowserSession

    api = answers_client
    with Session(api.engine) as db, db.begin():
        browser_id = db.get(Experience, api.session_id).browser_session_id
        db.get(BrowserSession, browser_id).expires_at = api.clock[0] + 30
    token = api.token()
    created = api.submit(token)
    assert created.status_code == 201
    api.clock[0] += 31
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    replay = api.submit(token)
    assert replay.status_code == 200
    assert replay.json() == created.json()
    assert_error(
        api.client.get(ANSWERS, headers=api.headers, params={"session_id": api.session_id}),
        401,
        "AUTH_REQUIRED",
    )
    api.clock[0] += 89
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerSubmission)) is None
        assert db.scalar(select(AnswerPairing)) is None


@pytest.mark.parametrize("claimed", [False, True])
def test_ending_immediately_erases_unsubmitted_code_or_token_without_waiting_for_sweep(
    answers_client, claimed
):
    api = answers_client
    pairing = api.pair()
    token = None
    if claimed:
        response = api.native.post(CLAIM, json={"pairing_code": pairing["pairing_code"]})
        assert response.status_code == 200
        token = response.json()["submission_token"]
    assert end(api.client, api.headers, api.lease_id).status_code == 202
    with Session(api.engine) as db:
        row = db.get(AnswerPairing, pairing["pairing_id"])
        assert row.code_hash is None
        assert row.token_hash is None
        assert row.revoked_at is not None
        assert db.scalar(select(AnswerSubmission)) is None
    if claimed:
        assert_error(api.submit(token), 401, "SUBMISSION_AUTH_REQUIRED")
    else:
        assert_error(
            api.native.post(CLAIM, json={"pairing_code": pairing["pairing_code"]}),
            403,
            "PAIRING_INVALID",
        )


def test_cleanup_keeps_recent_issue_quota_then_removes_expired_codes_and_claim_windows(
    answers_client,
):
    api = answers_client
    for _ in range(3):
        api.pair()
    assert_error(api.native.post(CLAIM, json={"pairing_code": "Z" * 12}), 403, "PAIRING_INVALID")
    api.clock[0] += 59
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    assert_error(
        api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body()), 429, "RATE_LIMITED"
    )
    api.clock[0] += 62
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerPairing)) is None
        assert db.scalar(select(AnswerClaimWindow)) is None
        assert db.get(Experience, api.session_id).expires_at == api.clock[0] - 121 + 1200
    # Keep this an issuance-quota test rather than a heartbeat expiry test.
    with write_session(api.engine) as db:
        db.get(Experience, api.session_id).last_heartbeat_at = api.clock[0]
    api.pair()


@pytest.mark.parametrize("legacy_revision", [None, "0003_lifecycle", "0004_desktop_heartbeat"])
def test_maintenance_never_creates_or_automigrates_an_unready_database(
    settings, monkeypatch, legacy_revision
):
    configured = settings.model_copy(update={"public_origin": ORIGIN})
    if legacy_revision:
        command.upgrade(migration_config(configured), legacy_revision)
    calls = []
    monkeypatch.setattr(
        answers_maintenance, "cleanup_answers", lambda *_args, **_kwargs: calls.append(True)
    )
    with TestClient(create_app(configured), base_url=ORIGIN) as client:
        assert client.get("/api/ready").status_code == 503
    assert calls == []
    if legacy_revision:
        engine = build_engine(configured)
        try:
            assert "answer_pairings" not in inspect(engine).get_table_names()
            with engine.connect() as connection:
                assert (
                    connection.scalar(text("SELECT version_num FROM alembic_version"))
                    == legacy_revision
                )
        finally:
            engine.dispose()
    else:
        assert not configured.database_path.exists()


def test_maintenance_retries_a_failed_sweep_without_exposing_the_database_error(
    monkeypatch, caplog
):
    sweeps, checks = [], []

    def ready(*_args):
        checks.append(True)
        return True

    def cleanup(_engine, *, settings):
        sweeps.append(True)
        if len(sweeps) == 1:
            raise RuntimeError("private-database-error-marker")

    class TwoTicks:
        def is_set(self):
            return len(sweeps) >= 2 or len(checks) >= 3

        async def wait(self):
            # Simulate the periodic timeout without a wall-clock sleep.
            raise TimeoutError

    monkeypatch.setattr(answers_maintenance, "database_is_ready", ready)
    monkeypatch.setattr(answers_maintenance, "cleanup_answers", cleanup)
    state = SimpleNamespace(
        engine=object(), settings=object(), expected_schema_heads={"0005_answers"}
    )
    asyncio.run(answers_maintenance.run_answers_maintenance(state, TwoTicks()))
    assert len(sweeps) == len(checks) == 2
    assert "private-database-error-marker" not in caplog.text
