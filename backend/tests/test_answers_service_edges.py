"""Secret collision, cleanup, and post-read deadline regressions."""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_answers_api import ANSWERS, CLAIM, PAIRINGS, assert_error
from test_answers_api import answers_client as answers_client

from app import answers_service
from app.answers_maintenance import cleanup_if_ready
from app.models import (
    AnswerClaimWindow,
    AnswerPairing,
    AnswerSubmission,
    BrowserSession,
    Experience,
)
from app.security import token_digest
from app.session_service import write_session


@pytest.fixture(autouse=True)
def explicit_maintenance(monkeypatch):
    # These tests control time, reserved digests, and cleanup explicitly.
    async def idle(_state, stopping):
        await stopping.wait()

    monkeypatch.setattr("app.application.run_answers_maintenance", idle)


@pytest.fixture
def heartbeat_client(answers_client, monkeypatch):
    # The common security gate must observe the same deterministic boundary.
    monkeypatch.setattr("app.security.timestamp", lambda: answers_client.clock[0])
    return answers_client


def reserve_secret(api, *, code=None, token=None):
    """An unrelated historical lease still owns the unique digest."""
    with Session(api.engine) as db, db.begin():
        owner = db.get(Experience, api.session_id).browser_session_id
        experience = Experience(
            id=str(uuid4()),
            browser_session_id=owner,
            lease_id=str(uuid4()),
            scenario="incident-response",
            contract_version="incident-response.v1",
            status="ENDED",
            created_at=api.clock[0],
            preparation_deadline=api.clock[0] + 60,
            expires_at=api.clock[0] + 1200,
        )
        db.add(experience)
        db.flush()
        db.add(
            AnswerPairing(
                id=str(uuid4()),
                experience_id=experience.id,
                code_hash=token_digest(code) if code else None,
                token_hash=token_digest(token) if token else None,
                created_at=api.clock[0],
                code_expires_at=api.clock[0] + 120,
                claimed_at=api.clock[0] if token else None,
                token_expires_at=api.clock[0] + 1200 if token else None,
            )
        )


def test_pairing_code_collision_retries_without_changing_the_reserved_pairing(
    answers_client, monkeypatch
):
    api = answers_client
    reserve_secret(api, code="A" * 12)
    candidates = iter("A" * 12 + "B" * 12)
    monkeypatch.setattr(answers_service.secrets, "choice", lambda _alphabet: next(candidates))
    assert api.pair()["pairing_code"] == "B" * 12
    with Session(api.engine) as db:
        assert (
            db.scalar(
                select(AnswerPairing).where(AnswerPairing.code_hash == token_digest("A" * 12))
            )
            is not None
        )


def test_pairing_code_collision_exhaustion_is_bounded_and_rolls_back_rotation(
    answers_client, monkeypatch
):
    api = answers_client
    original_code = api.pair()["pairing_code"]
    reserve_secret(api, code="A" * 12)
    calls = []

    def occupied(_alphabet):
        calls.append(True)
        return "A"

    monkeypatch.setattr(answers_service.secrets, "choice", occupied)
    response = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
    assert_error(response, 503, "DATABASE_UNAVAILABLE")
    assert len(calls) == 5 * 12
    assert api.native.post(CLAIM, json={"pairing_code": original_code}).status_code == 200


def test_submission_token_collision_retries_with_a_fresh_32_byte_token(answers_client, monkeypatch):
    api = answers_client
    reserve_secret(api, token="A" * 43)
    code = api.pair()["pairing_code"]
    candidates = iter(["A" * 43, "B" * 43])
    sizes = []

    def next_token(size):
        sizes.append(size)
        return next(candidates)

    monkeypatch.setattr(answers_service.secrets, "token_urlsafe", next_token)
    response = api.native.post(CLAIM, json={"pairing_code": code})
    assert response.status_code == 200, response.text
    assert response.json()["submission_token"] == "B" * 43
    assert sizes == [32, 32]


def test_submission_token_collision_exhaustion_preserves_code_and_counts_failed_claim(
    answers_client, monkeypatch
):
    api = answers_client
    reserve_secret(api, token="A" * 43)
    code = api.pair()["pairing_code"]
    sizes = []

    def occupied(size):
        sizes.append(size)
        return "A" * 43

    monkeypatch.setattr(answers_service.secrets, "token_urlsafe", occupied)
    response = api.native.post(CLAIM, json={"pairing_code": code})
    assert_error(response, 503, "DATABASE_UNAVAILABLE")
    assert sizes == [32] * 5
    with Session(api.engine) as db:
        pairing = db.scalar(
            select(AnswerPairing).where(AnswerPairing.code_hash == token_digest(code))
        )
        assert pairing.claimed_at is None
        assert pairing.token_hash is None
        assert db.get(AnswerClaimWindow, api.clock[0] - api.clock[0] % 60).attempts == 1
    monkeypatch.setattr(answers_service.secrets, "token_urlsafe", lambda _size: "B" * 43)
    assert api.native.post(CLAIM, json={"pairing_code": code}).status_code == 200


def test_cleanup_preserves_recent_rotations_for_the_rolling_issuance_budget(answers_client):
    api = answers_client
    for _ in range(3):
        api.pair()
    api.clock[0] += 10
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    denied = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
    assert_error(denied, 429, "RATE_LIMITED")
    api.clock[0] += 51
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    api.pair()


def test_cleanup_retains_the_exact_receipt_grant_then_erases_only_its_digest(answers_client):
    api = answers_client
    token = api.token()
    first = api.submit(token)
    assert first.status_code == 201, first.text
    with Session(api.engine) as db, db.begin():
        db.get(Experience, api.session_id).status = "ENDED"
    api.clock[0] += 119
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    replay = api.submit(token)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    api.clock[0] += 1
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    assert_error(api.submit(token), 401, "SUBMISSION_AUTH_REQUIRED")
    with Session(api.engine) as db:
        pairing = db.scalar(select(AnswerPairing))
        assert pairing.token_hash is None
        assert db.scalar(select(AnswerSubmission)) is not None
    owned = api.client.get(ANSWERS, headers=api.headers, params={"session_id": api.session_id})
    assert owned.status_code == 200
    assert owned.json() == first.json()


def test_cleanup_deletes_expired_answer_data_before_its_foreign_key_pairing(answers_client):
    api = answers_client
    token = api.token()
    assert api.submit(token).status_code == 201
    with Session(api.engine) as db:
        submission = db.scalar(select(AnswerSubmission))
        owner = db.get(BrowserSession, db.get(Experience, api.session_id).browser_session_id)
        assert submission.expires_at == owner.expires_at
        api.clock[0] = submission.expires_at
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerSubmission)) is None
        assert db.scalar(select(AnswerPairing)) is None
        assert db.scalar(select(AnswerClaimWindow)) is None


@pytest.mark.parametrize("operation", ["issue", "claim", "submit"])
def test_time_expiring_during_common_lease_read_cannot_authorize_a_new_write(
    answers_client, operation
):
    api = answers_client
    code = api.pair()["pairing_code"] if operation == "claim" else None
    token = api.token() if operation == "submit" else None
    deadline = api.clock[0] + (120 if operation == "claim" else 1200)

    def advance_clock(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith("SELECT") and "FROM vm_slots" in statement:
            api.clock[0] = deadline

    event.listen(api.engine, "after_cursor_execute", advance_clock)
    try:
        if operation == "issue":
            response = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
        elif operation == "claim":
            response = api.native.post(CLAIM, json={"pairing_code": code})
        else:
            response = api.submit(token)
    finally:
        event.remove(api.engine, "after_cursor_execute", advance_clock)
    assert_error(
        response,
        403 if operation == "claim" else 409,
        "PAIRING_INVALID" if operation == "claim" else "SESSION_EXPIRED",
    )
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerSubmission)) is None


@pytest.mark.parametrize("operation", ["issue", "claim"])
def test_expiry_during_secret_collision_lookup_cannot_issue_or_consume_a_code(
    answers_client, operation
):
    api = answers_client
    code = api.pair()["pairing_code"] if operation == "claim" else None
    deadline = api.clock[0] + (120 if operation == "claim" else 1200)

    def advance_clock(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("SELECT answer_pairings.id"):
            api.clock[0] = deadline

    event.listen(api.engine, "after_cursor_execute", advance_clock)
    try:
        if operation == "issue":
            response = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
        else:
            response = api.native.post(CLAIM, json={"pairing_code": code})
    finally:
        event.remove(api.engine, "after_cursor_execute", advance_clock)
    assert_error(
        response,
        403 if operation == "claim" else 409,
        "PAIRING_INVALID" if operation == "claim" else "SESSION_EXPIRED",
    )


@pytest.mark.parametrize("operation", ["issue", "claim", "submit"])
def test_answer_writes_use_the_configured_heartbeat_timeout(heartbeat_client, operation):
    api = heartbeat_client
    api.settings.heartbeat_timeout_seconds = 120
    code = api.pair()["pairing_code"] if operation == "claim" else None
    token = api.token() if operation == "submit" else None
    with write_session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        row.last_heartbeat_at = api.clock[0] - 60
        row.disconnect_deadline = None
    if operation == "issue":
        response = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
    elif operation == "claim":
        response = api.native.post(CLAIM, json={"pairing_code": code})
    else:
        response = api.submit(token)
    assert response.status_code == (200 if operation == "claim" else 201), response.text


@pytest.mark.parametrize("operation", ["issue", "claim", "submit"])
def test_answer_writes_cannot_cross_the_exact_heartbeat_deadline(heartbeat_client, operation):
    api = heartbeat_client
    api.settings.heartbeat_timeout_seconds = 45
    code = api.pair()["pairing_code"] if operation == "claim" else None
    token = api.token() if operation == "submit" else None
    with write_session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        row.last_heartbeat_at = api.clock[0] - 44
        row.disconnect_deadline = None
    api.clock[0] += 1
    if operation == "issue":
        response = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
    elif operation == "claim":
        response = api.native.post(CLAIM, json={"pairing_code": code})
    else:
        response = api.submit(token)
    assert_error(
        response,
        403 if operation == "claim" else 409,
        "PAIRING_INVALID" if operation == "claim" else "SESSION_EXPIRED",
    )


def test_answer_cleanup_uses_configured_timeout_and_preserves_receipt_after_heartbeat_expiry(
    heartbeat_client,
):
    api = heartbeat_client
    api.settings.heartbeat_timeout_seconds = 120
    token = api.token()
    with write_session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        row.last_heartbeat_at = api.clock[0] - 60
        row.disconnect_deadline = None
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    first = api.submit(token)
    assert first.status_code == 201, first.text
    # A completed receipt remains readable after heartbeat authority has ended.
    api.clock[0] += 60
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    replay = api.submit(token)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()


def test_cleanup_revokes_an_unsubmitted_grant_at_nondefault_heartbeat_boundary(heartbeat_client):
    api = heartbeat_client
    api.settings.heartbeat_timeout_seconds = 45
    token = api.token()
    with write_session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        row.last_heartbeat_at = api.clock[0] - 44
        row.disconnect_deadline = None
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    with Session(api.engine) as db:
        assert db.scalar(select(AnswerPairing)).token_hash == token_digest(token)
    api.clock[0] += 1
    answers_service.cleanup_answers(api.engine, api.clock[0], settings=api.settings)
    assert_error(api.submit(token), 401, "SUBMISSION_AUTH_REQUIRED")


@pytest.mark.parametrize("operation", ["issue", "claim", "submit"])
def test_heartbeat_expiring_during_common_read_blocks_new_answer_authority(
    heartbeat_client, operation
):
    api = heartbeat_client
    api.settings.heartbeat_timeout_seconds = 45
    code = api.pair()["pairing_code"] if operation == "claim" else None
    token = api.token() if operation == "submit" else None
    start = api.clock[0]
    with write_session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        row.last_heartbeat_at = start - 44
        row.disconnect_deadline = None

    def advance_clock(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith("SELECT") and "FROM vm_slots" in statement:
            api.clock[0] = start + 1

    event.listen(api.engine, "after_cursor_execute", advance_clock)
    try:
        if operation == "issue":
            response = api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
        elif operation == "claim":
            response = api.native.post(CLAIM, json={"pairing_code": code})
        else:
            response = api.submit(token)
    finally:
        event.remove(api.engine, "after_cursor_execute", advance_clock)
    assert_error(
        response,
        403 if operation == "claim" else 409,
        "PAIRING_INVALID" if operation == "claim" else "SESSION_EXPIRED",
    )


@pytest.mark.parametrize("timeout,age", [(120, 60), (45, 45)])
def test_maintenance_forwards_actual_application_heartbeat_settings(heartbeat_client, timeout, age):
    api = heartbeat_client
    api.settings.heartbeat_timeout_seconds = timeout
    token = api.token()
    with write_session(api.engine) as db:
        row = db.get(Experience, api.session_id)
        row.last_heartbeat_at = api.clock[0] - age
        row.disconnect_deadline = None
    asyncio.run(cleanup_if_ready(api.app.state))
    submitted = api.submit(token)
    if age == timeout:
        assert_error(submitted, 401, "SUBMISSION_AUTH_REQUIRED")
    else:
        assert submitted.status_code == 201, submitted.text
