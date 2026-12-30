"""Public #9 v1 pairing, immutable answers, and lifecycle integration."""

import copy
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Barrier
from time import time
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_lifecycle_api import ORIGIN, FakeAgent, bootstrap, end

from app.application import create_app
from app.database import migration_config
from app.lifecycle import LifecycleService
from app.models import BrowserSession, Experience, VmSlot
from app.security import utc_string

VERSION = "incident-response.v1"
PAIRINGS = "/api/session/answer-pairings"
CLAIM = f"{PAIRINGS}/claim"
ANSWERS = "/api/session/answers"
SAMPLE_ANSWERS = {
    "11": [2],
    "12": [1],
    "13": [2],
    "14": [2],
    "15": [0],
    "18": [0],
    "22": [0, 1, 2],
    "23": [0],
    "25": [1],
    "26": [2],
}


@dataclass
class AnswerClient:
    app: object
    client: TestClient
    native: TestClient
    headers: dict
    settings: object
    session_id: str
    lease_id: str
    clock: list[int]

    @property
    def engine(self):
        return self.app.state.engine

    def pairing_body(self):
        return {
            "session_id": self.session_id,
            "lease_id": self.lease_id,
            "contract_version": VERSION,
        }

    def payload(self):
        return {
            **self.pairing_body(),
            "scenario_id": "incident-response",
            "answers": copy.deepcopy(SAMPLE_ANSWERS),
            "final_choice": {"28": [0]},
        }

    def pair(self):
        response = self.client.post(PAIRINGS, headers=self.headers, json=self.pairing_body())
        assert response.status_code == 201, response.text
        return response.json()

    def token(self):
        response = self.native.post(CLAIM, json={"pairing_code": self.pair()["pairing_code"]})
        assert response.status_code == 200, response.text
        return response.json()["submission_token"]

    def submit(self, token, *, key="final-request", payload=None):
        return self.native.post(
            ANSWERS,
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key},
            json=self.payload() if payload is None else payload,
        )

    def snapshot(self):
        with Session(self.engine) as db:
            row, slot = db.get(Experience, self.session_id), db.get(VmSlot, 1)
            return (
                row.status,
                row.expires_at,
                row.disconnect_deadline,
                slot.state,
                slot.current_experience_id,
                slot.reset_operation_id,
            )


@pytest.fixture
def answers_client(settings, monkeypatch):
    configured = settings.model_copy(update={"public_origin": ORIGIN})
    command.upgrade(migration_config(configured), "head")
    app = create_app(configured)
    clock = [int(time())]
    monkeypatch.setattr("app.answers_service.timestamp", lambda: clock[0])
    with TestClient(app, base_url=ORIGIN) as client:
        headers = bootstrap(client)
        session_id, lease_id = str(uuid4()), str(uuid4())
        with Session(app.state.engine) as db, db.begin():
            browser = db.scalar(select(BrowserSession))
            db.add(
                Experience(
                    id=session_id,
                    browser_session_id=browser.id,
                    lease_id=lease_id,
                    scenario="incident-response",
                    contract_version=VERSION,
                    status="ACTIVE",
                    created_at=clock[0],
                    preparation_deadline=clock[0] + 60,
                    expires_at=clock[0] + 1200,
                    disconnect_deadline=None,
                )
            )
            db.flush()
            slot = db.get(VmSlot, 1)
            slot.state, slot.current_experience_id = "ACTIVE", session_id
        # Native requests intentionally have neither browser cookies nor Origin.
        native = TestClient(app, base_url=ORIGIN)
        try:
            yield AnswerClient(
                app, client, native, headers, configured, session_id, lease_id, clock
            )
        finally:
            native.close()


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert response.headers["cache-control"] == "no-store"


def test_pair_claim_submit_and_owner_read_preserve_the_active_lease(answers_client):
    api = answers_client
    original = api.snapshot()
    pairing = api.pair()
    UUID(pairing["pairing_id"])
    assert re.fullmatch(r"[0123456789ABCDEFGHJKMNPQRSTVWXYZ]{12}", pairing["pairing_code"])
    assert pairing["pairing_expires_at"] == utc_string(api.clock[0] + 120)
    claimed = api.native.post(CLAIM, json={"pairing_code": pairing["pairing_code"]})
    assert claimed.status_code == 200, claimed.text
    grant = claimed.json()
    for response in (pairing, grant):
        assert response["session_id"] == api.session_id
        assert response["lease_id"] == api.lease_id
        assert response["contract_version"] == VERSION
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", grant["submission_token"])
    assert grant["expires_at"] == utc_string(original[1])
    missing = api.client.get(ANSWERS, headers=api.headers, params={"session_id": api.session_id})
    assert missing.status_code == 200
    assert missing.json() == {"submission": None}
    created = api.submit(grant["submission_token"])
    assert created.status_code == 201, created.text
    submission = created.json()["submission"]
    assert submission["session_id"] == api.session_id
    assert submission["lease_id"] == api.lease_id
    assert submission["contract_version"] == VERSION
    assert submission["status"] == "submitted"
    assert submission["score"] == {
        "account_protection": 50,
        "ransomware_response": 40,
        "total": 90,
        "max": 100,
    }
    assert (submission["ending_id"], submission["ending_stage_id"]) == ("END_02", "30")
    assert submission["source"] == "guide_choices"
    assert submission["submitted_at"] == utc_string(api.clock[0])
    assert submission["answers"] == SAMPLE_ANSWERS
    assert submission["final_choice"] == {"28": [0]}
    assert submission["question_results"]["23"] == {
        "selected": [0],
        "correct": False,
        "points": 0,
        "max_points": 10,
    }
    lookup = api.client.get(ANSWERS, headers=api.headers, params={"session_id": api.session_id})
    assert lookup.status_code == 200
    assert lookup.json() == created.json()
    assert created.headers["cache-control"] == claimed.headers["cache-control"] == "no-store"
    assert api.snapshot() == original


def test_pairing_expires_at_the_original_lease_deadline(answers_client):
    api = answers_client
    with Session(api.engine) as db, db.begin():
        db.get(Experience, api.session_id).expires_at = api.clock[0] + 20
    pairing = api.pair()
    assert pairing["pairing_expires_at"] == utc_string(api.clock[0] + 20)
    api.clock[0] += 20
    assert_error(
        api.native.post(CLAIM, json={"pairing_code": pairing["pairing_code"]}),
        403,
        "PAIRING_INVALID",
    )


def test_rotation_revokes_old_codes_and_unsubmitted_tokens(answers_client):
    api = answers_client
    first, second = api.pair()["pairing_code"], api.pair()["pairing_code"]
    assert_error(api.native.post(CLAIM, json={"pairing_code": first}), 403, "PAIRING_INVALID")
    claimed = api.native.post(CLAIM, json={"pairing_code": second})
    assert claimed.status_code == 200
    token = claimed.json()["submission_token"]
    assert_error(api.native.post(CLAIM, json={"pairing_code": second}), 403, "PAIRING_INVALID")
    api.pair()
    assert_error(api.submit(token), 401, "SUBMISSION_AUTH_REQUIRED")


def test_web_pairing_requires_owner_origin_csrf_and_pinned_version(answers_client):
    api = answers_client
    body = api.pairing_body()
    for headers in (
        {"Cookie": api.headers["Cookie"], "X-CSRF-Token": api.headers["X-CSRF-Token"]},
        {**api.headers, "Origin": "https://other.example"},
    ):
        assert_error(api.native.post(PAIRINGS, headers=headers, json=body), 403, "ORIGIN_FORBIDDEN")
    assert_error(
        api.native.post(PAIRINGS, headers=[*api.headers.items(), ("Origin", ORIGIN)], json=body),
        403,
        "ORIGIN_FORBIDDEN",
    )
    assert_error(
        api.native.post(PAIRINGS, headers={"Origin": ORIGIN}, json=body), 401, "AUTH_REQUIRED"
    )
    assert_error(
        api.native.post(PAIRINGS, headers={**api.headers, "X-CSRF-Token": "0" * 64}, json=body),
        403,
        "CSRF_INVALID",
    )
    assert_error(
        api.native.post(
            PAIRINGS,
            headers=[*api.headers.items(), ("X-CSRF-Token", api.headers["X-CSRF-Token"])],
            json=body,
        ),
        403,
        "CSRF_INVALID",
    )
    with Session(api.engine) as db, db.begin():
        db.get(Experience, api.session_id).contract_version = None
    assert_error(
        api.client.post(PAIRINGS, headers=api.headers, json=body), 409, "CONTRACT_NOT_PINNED"
    )


def test_other_browser_and_unrelated_uuid_cannot_read_or_pair(answers_client):
    api = answers_client
    other = bootstrap(api.native)
    assert_error(
        api.native.post(PAIRINGS, headers=other, json=api.pairing_body()), 403, "SESSION_FORBIDDEN"
    )
    assert_error(
        api.native.get(ANSWERS, headers=other, params={"session_id": api.session_id}),
        404,
        "SESSION_NOT_FOUND",
    )
    assert_error(
        api.client.get(ANSWERS, headers=api.headers, params={"session_id": str(uuid4())}),
        404,
        "SESSION_NOT_FOUND",
    )


@pytest.mark.parametrize("field", ["session_id", "lease_id", "contract_version"])
def test_pairing_and_submission_are_bound_to_the_exact_session_lease_and_version(
    answers_client, field
):
    api = answers_client
    token = api.token()
    replacement = "incident-response.v2" if field == "contract_version" else str(uuid4())
    status, code = (
        (409, "CONTRACT_VERSION_MISMATCH")
        if field == "contract_version"
        else (403, "SESSION_FORBIDDEN")
    )
    body = {**api.pairing_body(), field: replacement}
    assert_error(api.client.post(PAIRINGS, headers=api.headers, json=body), status, code)
    payload = {**api.payload(), field: replacement}
    assert_error(api.submit(token, payload=payload), status, code)
    assert api.submit(token).status_code == 201


@pytest.mark.parametrize("path", [CLAIM, ANSWERS])
def test_native_origin_is_optional_but_wrong_or_duplicate_origin_is_forbidden(answers_client, path):
    api = answers_client
    code = api.pair()["pairing_code"]
    token = None
    if path == ANSWERS:
        token = api.native.post(CLAIM, json={"pairing_code": code}).json()["submission_token"]
    for origin in ([("Origin", "https://other.example")], [("Origin", ORIGIN), ("Origin", ORIGIN)]):
        headers, body = [*origin], {"pairing_code": code}
        if path == ANSWERS:
            headers.extend(
                [("Authorization", f"Bearer {token}"), ("Idempotency-Key", "native-origin")]
            )
            body = api.payload()
        assert_error(api.native.post(path, headers=headers, json=body), 403, "ORIGIN_FORBIDDEN")


def test_pairing_rate_limit_is_per_experience_and_does_not_slide_deadlines(answers_client):
    api = answers_client
    original = api.snapshot()
    for _ in range(3):
        api.pair()
    assert_error(
        api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body()), 429, "RATE_LIMITED"
    )
    assert api.snapshot() == original
    api.clock[0] += 61
    api.pair()


def test_invalid_claim_attempts_are_counted_in_the_shared_database(answers_client):
    api = answers_client
    for _ in range(30):
        assert_error(
            api.native.post(CLAIM, json={"pairing_code": "Z" * 12}), 403, "PAIRING_INVALID"
        )
    second_app = create_app(api.settings)
    with TestClient(second_app, base_url=ORIGIN) as second:
        assert_error(second.post(CLAIM, json={"pairing_code": "Z" * 12}), 429, "RATE_LIMITED")
        api.clock[0] += 61
        assert_error(second.post(CLAIM, json={"pairing_code": "Z" * 12}), 403, "PAIRING_INVALID")


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_question",
        "unknown_question",
        "boolean",
        "numeric_string",
        "float",
        "empty_choice",
        "duplicate_choice",
        "unknown_choice",
        "extra_score",
        "bad_final",
    ],
)
def test_invalid_snapshot_is_rejected_without_consuming_the_grant(answers_client, mutation):
    api = answers_client
    token = api.token()
    payload = api.payload()
    if mutation == "missing_question":
        del payload["answers"]["11"]
    elif mutation == "unknown_question":
        payload["answers"]["99"] = [0]
    elif mutation == "boolean":
        payload["answers"]["12"] = [True]
    elif mutation == "numeric_string":
        payload["answers"]["12"] = ["1"]
    elif mutation == "float":
        payload["answers"]["12"] = [1.0]
    elif mutation == "empty_choice":
        payload["answers"]["22"] = []
    elif mutation == "duplicate_choice":
        payload["answers"]["22"] = [0, 1, 1, 2]
    elif mutation == "unknown_choice":
        payload["answers"]["22"] = [4]
    elif mutation == "extra_score":
        payload["score"] = 100
    else:
        payload["final_choice"] = {"28": [2]}
    assert_error(api.submit(token, payload=payload), 422, "VALIDATION_ERROR")
    assert api.submit(token).status_code == 201


def test_duplicate_json_keys_and_oversized_bodies_are_rejected(answers_client):
    api = answers_client
    token = api.token()
    wire = json.dumps(api.payload()).replace('"11": [2]', '"11": [2], "11": [0]')
    headers = {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": "body-validation",
        "Content-Type": "application/json",
    }
    assert_error(api.native.post(ANSWERS, headers=headers, content=wire), 422, "VALIDATION_ERROR")
    assert_error(
        api.native.post(ANSWERS, headers=headers, content=json.dumps(api.payload()) + " " * 8192),
        413,
        "PAYLOAD_TOO_LARGE",
    )
    for path, body, auth in (
        (PAIRINGS, api.pairing_body(), api.headers),
        (CLAIM, {"pairing_code": "Z" * 12}, {}),
    ):
        assert_error(
            api.native.post(
                path,
                headers={**auth, "Content-Type": "application/json"},
                content=json.dumps(body) + " " * 2048,
            ),
            413,
            "PAYLOAD_TOO_LARGE",
        )
    assert api.submit(token).status_code == 201


def test_bearer_auth_has_no_cookie_fallback_and_never_echoes_secrets(answers_client, caplog):
    api = answers_client
    token = api.token()
    for authorization in (None, "Bearer not-the-token", f"Basic {token}"):
        headers = {**api.headers, "Idempotency-Key": "wrong-auth"}
        if authorization is not None:
            headers["Authorization"] = authorization
        response = api.client.post(ANSWERS, headers=headers, json=api.payload())
        assert_error(response, 401, "SUBMISSION_AUTH_REQUIRED")
        assert token not in response.text
    duplicate = [
        ("Authorization", f"Bearer {token}"),
        ("Authorization", f"Bearer {token}"),
        ("Idempotency-Key", "duplicate-auth"),
    ]
    assert_error(
        api.native.post(ANSWERS, headers=duplicate, json=api.payload()),
        401,
        "SUBMISSION_AUTH_REQUIRED",
    )
    assert token not in caplog.text
    assert api.submit(token).status_code == 201


def test_only_digests_of_pairing_codes_and_submission_tokens_are_persisted(answers_client, caplog):
    from app.models import Base

    api = answers_client
    code = api.pair()["pairing_code"]
    token = api.native.post(CLAIM, json={"pairing_code": code}).json()["submission_token"]
    assert api.submit(token).status_code == 201
    with api.engine.connect() as connection:
        persisted = repr(
            [connection.execute(table.select()).all() for table in Base.metadata.sorted_tables]
        )
    for secret in (code, token):
        assert secret not in persisted
        assert secret not in caplog.text


def test_submission_grant_does_not_authorize_web_reads_or_session_control(answers_client):
    api = answers_client
    token = api.token()
    headers = {
        "Origin": ORIGIN,
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": "not-a-browser",
    }
    assert_error(
        api.native.get(ANSWERS, headers=headers, params={"session_id": api.session_id}),
        401,
        "AUTH_REQUIRED",
    )
    assert_error(
        api.native.post(PAIRINGS, headers=headers, json=api.pairing_body()), 401, "AUTH_REQUIRED"
    )
    assert_error(
        api.native.post("/api/session/end", headers=headers, json={"lease_id": api.lease_id}),
        401,
        "AUTH_REQUIRED",
    )
    assert api.submit(token).status_code == 201


def test_exact_replay_is_normalized_and_conflicting_resubmission_is_immutable(answers_client):
    api = answers_client
    token = api.token()
    first = api.submit(token)
    assert first.status_code == 201
    reordered = api.payload()
    reordered["answers"] = dict(reversed(list(reordered["answers"].items())))
    reordered["answers"]["22"] = [2, 0, 1]
    replay = api.submit(token, payload=reordered)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    altered = api.payload()
    altered["answers"]["11"] = [0]
    assert_error(api.submit(token, payload=altered), 409, "IDEMPOTENCY_CONFLICT")
    assert_error(api.submit(token, key="new-key"), 409, "RESULT_ALREADY_SUBMITTED")
    assert_error(
        api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body()),
        409,
        "RESULT_ALREADY_SUBMITTED",
    )


def test_receipt_replays_after_end_reset_and_new_lease_without_touching_that_lease(answers_client):
    api = answers_client
    token = api.token()
    first = api.submit(token)
    assert first.status_code == 201
    assert end(api.client, api.headers, api.lease_id).status_code == 202
    new_session, new_lease = str(uuid4()), str(uuid4())
    with Session(api.engine) as db, db.begin():
        old = db.get(Experience, api.session_id)
        db.add(
            Experience(
                id=new_session,
                browser_session_id=old.browser_session_id,
                lease_id=new_lease,
                scenario="incident-response",
                contract_version=VERSION,
                status="ACTIVE",
                created_at=api.clock[0],
                preparation_deadline=api.clock[0] + 60,
                expires_at=api.clock[0] + 900,
                disconnect_deadline=None,
            )
        )
        db.flush()
        slot = db.get(VmSlot, 1)
        slot.state, slot.current_experience_id, slot.reset_operation_id = (
            "ACTIVE",
            new_session,
            None,
        )
    api.clock[0] += 119
    replay = api.submit(token)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert_error(api.submit(token, key="another-key-after-end"), 409, "RESULT_ALREADY_SUBMITTED")
    changed = api.payload()
    changed["final_choice"] = {"28": [1]}
    assert_error(api.submit(token, payload=changed), 409, "IDEMPOTENCY_CONFLICT")
    lookup = api.client.get(ANSWERS, headers=api.headers, params={"session_id": api.session_id})
    assert lookup.status_code == 200
    assert lookup.json() == first.json()
    with Session(api.engine) as db:
        assert db.get(VmSlot, 1).current_experience_id == new_session
        assert db.get(Experience, new_session).expires_at == api.clock[0] - 119 + 900
        assert db.get(Experience, new_session).disconnect_deadline is None
    api.clock[0] += 2
    assert_error(api.submit(token), 401, "SUBMISSION_AUTH_REQUIRED")


@pytest.mark.parametrize("expired", ["lease", "grace", "browser", "ended"])
def test_first_submission_cannot_revive_an_expired_or_ended_experience(answers_client, expired):
    api = answers_client
    token = api.token()
    with Session(api.engine) as db, db.begin():
        row = db.get(Experience, api.session_id)
        if expired == "lease":
            row.expires_at = api.clock[0]
        elif expired == "grace":
            row.disconnect_deadline = api.clock[0]
        elif expired == "browser":
            db.get(BrowserSession, row.browser_session_id).expires_at = api.clock[0]
        else:
            row.status, db.get(VmSlot, 1).state = "ENDED", "RESETTING"
    before = api.snapshot()
    denied = api.submit(token)
    assert denied.status_code in {401, 409}, denied.text
    assert api.snapshot() == before
    with Session(api.engine) as db:
        from app.models import AnswerSubmission

        assert db.scalar(select(AnswerSubmission)) is None


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_claim_and_submission_each_have_one_committed_result(answers_client, same_key):
    api = answers_client
    code = api.pair()["pairing_code"]
    barrier = Barrier(2)

    def claim(_):
        barrier.wait(timeout=3)
        return api.native.post(CLAIM, json={"pairing_code": code})

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(claim, range(2)))
    assert sorted(response.status_code for response in claims) == [200, 403]
    token = next(
        response.json()["submission_token"] for response in claims if response.status_code == 200
    )
    barrier = Barrier(2)

    def submit(index):
        barrier.wait(timeout=3)
        return api.submit(token, key="shared-key" if same_key else f"key-{index}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        submissions = list(pool.map(submit, range(2)))
    assert sorted(response.status_code for response in submissions) == (
        [200, 201] if same_key else [201, 409]
    )
    if same_key:
        assert submissions[0].json() == submissions[1].json()
    else:
        conflict = next(response for response in submissions if response.status_code == 409)
        assert_error(conflict, 409, "RESULT_ALREADY_SUBMITTED")


def test_storage_failure_rolls_back_token_consumption_and_can_be_retried(answers_client):
    from app.models import AnswerSubmission

    api = answers_client
    token = api.token()
    table = AnswerSubmission.__tablename__.upper()

    def unavailable(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.upper().startswith(f"INSERT INTO {table}"):
            raise OperationalError("synthetic write failure", {}, RuntimeError("private-marker"))

    event.listen(api.engine, "before_cursor_execute", unavailable)
    try:
        failed = api.submit(token)
    finally:
        event.remove(api.engine, "before_cursor_execute", unavailable)
    assert_error(failed, 503, "DATABASE_UNAVAILABLE")
    assert "private-marker" not in failed.text
    assert api.submit(token).status_code == 201
    assert api.submit(token).status_code == 200
    with Session(api.engine) as db:
        assert len(db.scalars(select(AnswerSubmission)).all()) == 1


@pytest.mark.parametrize("submitted,reset_failed", [(True, False), (True, True), (False, False)])
def test_lifecycle_result_keeps_game_score_separate_from_vm_reset(
    answers_client, submitted, reset_failed
):
    api = answers_client
    if submitted:
        assert api.submit(api.token()).status_code == 201
    assert end(api.client, api.headers, api.lease_id).status_code == 202
    assert api.client.get("/api/session/result", headers=api.headers).status_code == 409
    agent = FakeAgent()
    service = LifecycleService(api.engine, api.settings, agent, clock=lambda: api.clock[0])
    service.step(screens_drained=True)
    agent.fail = reset_failed
    service.step(screens_drained=True)
    response = api.client.get("/api/session/result", headers=api.headers)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["status"] == (
        "reset_failed" if reset_failed else "completed" if submitted else "interrupted"
    )
    assert result["answer_status"] == ("submitted" if submitted else "not_submitted")
    assert result["scoring_pending"] is False
    if submitted:
        assert result["game_result"]["score"]["total"] == 90
    else:
        assert result["game_result"] is None
