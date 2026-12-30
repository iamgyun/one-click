from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.database import build_engine, migration_config
from app.errors import ApiError
from app.lifecycle import LifecycleService, end_experience, request_retry
from app.models import BrowserSession, Experience, LifecycleOperation, LifecycleOutcome, VmSlot
from app.session_service import start_experience, write_session

NOW = 1_800_000_000


class FakeAgent:
    def __init__(self):
        self.reset_ids = []
        self.poll_ids = []
        self.ready = True
        self.raise_reset = False
        self.status = "RUNNING"
        self.result_ready = False
        self.on_health = None
        self.on_reset = None
        self.on_poll = None

    def health(self):
        if self.on_health:
            self.on_health()
        return dict.fromkeys(("ok", "vm_running", "vnc_ready", "app_ready", "vm_ready"), self.ready)

    def reset(self, operation_id):
        self.reset_ids.append(operation_id)
        if self.on_reset:
            self.on_reset()
        if self.raise_reset:
            raise TimeoutError("lost response with private detail")
        return {"operation_id": operation_id, "status": self.status, "ready": self.result_ready}

    def operation(self, operation_id):
        self.poll_ids.append(operation_id)
        if self.on_poll:
            self.on_poll()
        return {"operation_id": operation_id, "status": self.status, "ready": self.result_ready}


@pytest.fixture
def lifecycle(settings):
    command.upgrade(migration_config(settings), "head")
    engine = build_engine(settings)
    options = SimpleNamespace(
        reset_timeout_seconds=600,
        reconnect_grace_seconds=60,
        heartbeat_timeout_seconds=60,
        session_duration_seconds=1200,
    )
    clock = [NOW]
    agent = FakeAgent()
    service = LifecycleService(engine, options, agent, clock=lambda: clock[0])
    try:
        yield engine, options, clock, agent, service
    finally:
        engine.dispose()


def prepare(engine):
    browser_id = str(uuid4())
    with write_session(engine) as db:
        slot = db.get(VmSlot, 1)
        slot.state = "READY"
        browser = BrowserSession(
            id=browser_id,
            token_hash=uuid4().hex * 2,
            csrf_token=uuid4().hex * 2,
            created_at=NOW,
            expires_at=NOW + 86400,
        )
        db.add(browser)
        db.flush()
        experience, _ = start_experience(db, browser, "incident-response", "start", NOW, 60)
        return browser_id, experience.id, experience.lease_id


def operation_for(engine):
    with Session(engine) as db:
        slot = db.get(VmSlot, 1)
        operation = db.get(LifecycleOperation, slot.reset_operation_id)
        return slot.state, operation.id, operation.status, operation.error_code


def test_startup_requires_own_reset_success_not_health_and_drained_screens(lifecycle):
    engine, _, _, agent, service = lifecycle
    service.recover()
    state, operation_id, status, _ = operation_for(engine)
    assert (state, status) == ("RESETTING", "PENDING")
    service.step(screens_drained=False)
    assert agent.reset_ids == []
    assert service.snapshot_state() == "RESETTING"
    service.step(screens_drained=True)
    assert agent.reset_ids == [operation_id]
    assert service.snapshot_state() == "RESETTING"
    agent.status, agent.result_ready = "SUCCEEDED", True
    service.step(screens_drained=True)
    assert agent.poll_ids == [operation_id]
    assert service.snapshot_state() == "READY"


def test_activation_uses_clock_after_health_without_extending_existing_lease(lifecycle):
    engine, _, clock, agent, service = lifecycle
    _, experience_id, _ = prepare(engine)
    agent.on_health = lambda: clock.__setitem__(0, NOW + 10)
    service.step()
    with Session(engine) as db:
        experience = db.get(Experience, experience_id)
        assert experience.status == "ACTIVE"
        assert experience.expires_at == NOW + 1210
        assert experience.disconnect_deadline == NOW + 70
    clock[0] = NOW + 20
    service.step()
    with Session(engine) as db:
        assert db.get(Experience, experience_id).expires_at == NOW + 1210


@pytest.mark.parametrize("reason", ["SESSION_EXPIRED", "RECONNECT_TIMEOUT", "BROWSER_EXPIRED"])
def test_deadlines_terminalize_without_unsafe_reallocation(lifecycle, reason):
    engine, _, clock, agent, service = lifecycle
    browser_id, experience_id, _ = prepare(engine)
    service.step()
    with write_session(engine) as db:
        experience = db.get(Experience, experience_id)
        if reason == "SESSION_EXPIRED":
            experience.disconnect_deadline = None
            clock[0] = NOW + 1200
        elif reason == "RECONNECT_TIMEOUT":
            clock[0] = NOW + 60
        else:
            db.get(BrowserSession, browser_id).expires_at = NOW + 1
            clock[0] = NOW + 1
    service.step(screens_drained=False)
    with Session(engine) as db:
        experience = db.get(Experience, experience_id)
        assert experience.status == "EXPIRED"
        assert experience.end_reason == reason
        assert experience.ended_at == clock[0]
        slot = db.get(VmSlot, 1)
        assert slot.state == "RESETTING"
        assert slot.current_experience_id == experience_id
    assert agent.reset_ids == []


def test_half_open_desktop_expires_after_last_heartbeat_without_resetting_early(lifecycle):
    engine, options, clock, agent, service = lifecycle
    _, experience_id, _ = prepare(engine)
    service.step()
    with write_session(engine) as db:
        experience = db.get(Experience, experience_id)
        experience.disconnect_deadline = None  # WebSocket remains half open in a proxy.
        experience.last_heartbeat_at = NOW + 10
        original_expiry = experience.expires_at

    clock[0] = NOW + 10 + options.heartbeat_timeout_seconds - 1
    service.step()
    assert service.snapshot_state() == "ACTIVE"
    clock[0] += 1
    service.step(screens_drained=False)
    with Session(engine) as db:
        experience = db.get(Experience, experience_id)
        assert experience.status == "EXPIRED"
        assert experience.end_reason == "RECONNECT_TIMEOUT"
        assert experience.expires_at == original_expiry
        assert db.get(VmSlot, 1).state == "RESETTING"
    assert agent.reset_ids == []


def test_recorded_websocket_disconnect_keeps_its_full_grace_after_last_heartbeat(lifecycle):
    engine, options, clock, _, service = lifecycle
    _, experience_id, _ = prepare(engine)
    service.step()
    with write_session(engine) as db:
        experience = db.get(Experience, experience_id)
        experience.last_heartbeat_at = NOW
        experience.disconnect_deadline = NOW + 40 + options.reconnect_grace_seconds

    clock[0] = NOW + options.reconnect_grace_seconds
    service.step()
    assert service.snapshot_state() == "ACTIVE"
    clock[0] = NOW + 40 + options.reconnect_grace_seconds
    service.step(screens_drained=False)
    assert service.snapshot_state() == "RESETTING"


def test_health_wait_cannot_activate_expired_preparation(lifecycle):
    engine, _, clock, agent, service = lifecycle
    _, experience_id, _ = prepare(engine)
    agent.on_health = lambda: clock.__setitem__(0, NOW + 60)
    service.step()
    with Session(engine) as db:
        experience = db.get(Experience, experience_id)
        assert experience.status == "EXPIRED"
        assert experience.end_reason == "PREPARATION_TIMEOUT"
        assert experience.expires_at is None
    assert service.snapshot_state() == "RESETTING"


def test_lost_reset_reply_reuses_durable_id_after_restart(lifecycle):
    engine, options, clock, agent, service = lifecycle
    service.recover()
    agent.raise_reset = True
    service.step(screens_drained=True)
    first_id = agent.reset_ids[0]
    restarted = LifecycleService(engine, options, agent, clock=lambda: clock[0])
    restarted.recover()
    restarted.step(screens_drained=True)
    assert agent.reset_ids == [first_id, first_id]
    assert operation_for(engine)[1] == first_id
    assert operation_for(engine)[2] == "PENDING"
    agent.raise_reset = False
    restarted.step(screens_drained=True)
    agent.status, agent.result_ready = "SUCCEEDED", True
    restarted.step(screens_drained=True)
    assert service.snapshot_state() == "READY"


def test_restart_invalidates_owned_lease_and_existing_ready_state(lifecycle):
    engine, _, _, _, service = lifecycle
    _, experience_id, _ = prepare(engine)
    service.step()
    service.recover()
    with Session(engine) as db:
        experience = db.get(Experience, experience_id)
        assert experience.status == "EXPIRED"
        assert experience.end_reason == "SERVER_RESTARTED"
        assert db.get(VmSlot, 1).current_experience_id == experience_id
    assert service.snapshot_state() == "RESETTING"


@pytest.mark.parametrize(
    "status,ready,error",
    [("FAILED", False, "RESET_FAILED"), ("SUCCEEDED", False, "RESET_NOT_READY")],
)
def test_failed_reset_never_makes_vm_assignable_and_requires_explicit_retry(
    lifecycle, status, ready, error
):
    engine, options, clock, agent, service = lifecycle
    service.recover()
    previous = operation_for(engine)[1]
    agent.status, agent.result_ready = status, ready
    service.step(screens_drained=True)
    assert operation_for(engine) == ("ERROR", previous, "FAILED", error)
    service.recover()
    assert service.snapshot_state() == "ERROR"
    retried = request_retry(engine, options, clock[0])
    assert retried.id != previous
    assert operation_for(engine)[0] == "RESETTING"
    with pytest.raises(ApiError) as err:
        request_retry(engine, options, clock[0])
    assert err.value.code == "RESET_NOT_FAILED"


@pytest.mark.parametrize("reply_stage", ["submit", "poll"])
@pytest.mark.parametrize(
    "error_code",
    [
        "AGENT_RESTARTED",
        "AGENT_STOPPED",
        "JOURNAL_UNAVAILABLE",
        "JOURNAL_WRITE_FAILED",
        "READY_TIMEOUT",
        "RESET_FAILED",
        "VMRUN_FAILED",
        "VMRUN_TIMEOUT",
        "VMRUN_UNAVAILABLE",
        "VNC_CLIENTS_ACTIVE",
        "VNC_OWNER_UNVERIFIED",
        "VNC_PROBE_UNAVAILABLE",
        "WORKER_UNAVAILABLE",
    ],
)
def test_failed_reset_preserves_known_agent_failure_code(lifecycle, reply_stage, error_code):
    engine, _, _, agent, service = lifecycle
    service.recover()
    if reply_stage == "poll":
        service.step(screens_drained=True)
    operation_id = operation_for(engine)[1]

    def failed_reply(requested_id):
        assert requested_id == operation_id
        return {
            "operation_id": requested_id,
            "status": "FAILED",
            "ready": False,
            "error": error_code,
        }

    if reply_stage == "submit":
        agent.reset = failed_reply
    else:
        agent.operation = failed_reply
    service.step(screens_drained=True)
    assert operation_for(engine) == ("ERROR", operation_id, "FAILED", error_code)
    assert len(error_code) <= LifecycleOperation.__table__.c.error_code.type.length


@pytest.mark.parametrize("reply_stage", ["submit", "poll"])
@pytest.mark.parametrize(
    "error_fields",
    [
        {},
        {"error": None},
        {"error": "FUTURE_AGENT_FAILURE"},
        {"error": "X" * 49},
        {"error": "VM_SNAPSHOT_MISSING"},
        {"error": "vmrun failed at C:/private/secret.vmx with password=secret"},
        {"error": "VMRUN_TIMEOUT\nprivate output"},
        {"error": ["VMRUN_TIMEOUT"]},
        {"error": {"code": "VMRUN_TIMEOUT"}},
    ],
    ids=[
        "missing",
        "null",
        "unknown",
        "overlength",
        "startup-only",
        "raw-output",
        "multiline",
        "list",
        "object",
    ],
)
def test_failed_reset_replaces_unrecognized_agent_error(lifecycle, reply_stage, error_fields):
    engine, _, _, agent, service = lifecycle
    service.recover()
    if reply_stage == "poll":
        service.step(screens_drained=True)
    operation_id = operation_for(engine)[1]

    def failed_reply(requested_id):
        return {
            "operation_id": requested_id,
            "status": "FAILED",
            "ready": False,
            **error_fields,
        }

    if reply_stage == "submit":
        agent.reset = failed_reply
    else:
        agent.operation = failed_reply
    service.step(screens_drained=True)
    assert operation_for(engine) == ("ERROR", operation_id, "FAILED", "RESET_FAILED")


def test_reset_deadline_after_network_response_fails_closed(lifecycle):
    engine, _, clock, agent, service = lifecycle
    service.recover()
    agent.status, agent.result_ready = "SUCCEEDED", True
    agent.on_reset = lambda: clock.__setitem__(0, NOW + 600)
    service.step(screens_drained=True)
    assert operation_for(engine)[0::2] == ("ERROR", "FAILED")
    assert operation_for(engine)[3] == "RESET_TIMEOUT"


def test_screen_drain_failure_reaches_timeout_without_mutating_host(lifecycle):
    engine, _, clock, agent, service = lifecycle
    service.recover()
    clock[0] = NOW + 600
    service.step(screens_drained=False)
    assert operation_for(engine)[0] == "ERROR"
    assert operation_for(engine)[3] == "RESET_TIMEOUT"
    assert agent.reset_ids == []


def test_stale_agent_health_reply_cannot_revive_ended_experience(lifecycle):
    engine, options, _, agent, service = lifecycle
    browser_id, experience_id, lease_id = prepare(engine)

    def end_while_health_is_in_flight():
        with write_session(engine) as db:
            end_experience(
                db,
                db.get(BrowserSession, browser_id),
                lease_id,
                "end",
                NOW,
                options.reset_timeout_seconds,
            )

    agent.on_health = end_while_health_is_in_flight
    service.step()
    with Session(engine) as db:
        assert db.get(Experience, experience_id).status == "ENDED"
    assert service.snapshot_state() == "RESETTING"


def test_end_is_owned_idempotent_and_old_request_cannot_end_new_session(lifecycle):
    engine, options, clock, agent, service = lifecycle
    browser_id, experience_id, old_lease = prepare(engine)
    with write_session(engine) as db:
        browser = db.get(BrowserSession, browser_id)
        _, created = end_experience(
            db, browser, old_lease, "end", NOW, options.reset_timeout_seconds
        )
        assert created
    operation_id = operation_for(engine)[1]
    with write_session(engine) as db:
        browser = db.get(BrowserSession, browser_id)
        _, created = end_experience(
            db, browser, old_lease, "end", NOW, options.reset_timeout_seconds
        )
        assert not created
    assert operation_for(engine)[1] == operation_id
    agent.status, agent.result_ready = "SUCCEEDED", True
    service.step(screens_drained=True)
    with write_session(engine) as db:
        browser = db.get(BrowserSession, browser_id)
        new_experience, _ = start_experience(
            db, browser, "incident-response", "next-start", clock[0], 60
        )
        assert new_experience.id != experience_id
    with write_session(engine) as db:
        browser = db.get(BrowserSession, browser_id)
        _, created = end_experience(
            db, browser, old_lease, "end", NOW, options.reset_timeout_seconds
        )
        assert not created
    assert service.snapshot_state() == "PREPARING"
    with pytest.raises(ApiError) as err, write_session(engine) as db:
        end_experience(
            db,
            db.get(BrowserSession, browser_id),
            new_experience.lease_id,
            "end",
            NOW,
            options.reset_timeout_seconds,
        )
    assert err.value.code == "IDEMPOTENCY_CONFLICT"


def test_other_browser_cannot_end_owner_lease(lifecycle):
    engine, options, _, _, _ = lifecycle
    _, _, lease = prepare(engine)
    with Session(engine) as db:
        browser = db.scalar(select(BrowserSession))
        stranger = BrowserSession(
            id="stranger",
            token_hash="s" * 64,
            csrf_token="c" * 64,
            created_at=NOW,
            expires_at=NOW + 100,
        )
        db.expunge(browser)
    with pytest.raises(ApiError) as error, write_session(engine) as db:
        end_experience(db, stranger, lease, "end", NOW, options.reset_timeout_seconds)
    assert error.value.code == "SESSION_FORBIDDEN"


def test_latest_outcome_uses_end_order_when_creation_timestamps_tie(lifecycle):
    engine, _, _, agent, service = lifecycle
    browser_id, first_id, first_lease = prepare(engine)
    with write_session(engine) as db:
        end_experience(db, db.get(BrowserSession, browser_id), first_lease, "end-first", NOW, 600)
    agent.status, agent.result_ready = "SUCCEEDED", True
    service.step(screens_drained=True)
    with write_session(engine) as db:
        second, _ = start_experience(
            db, db.get(BrowserSession, browser_id), "incident-response", "start-second", NOW, 60
        )
    with write_session(engine) as db:
        end_experience(
            db, db.get(BrowserSession, browser_id), second.lease_id, "end-second", NOW, 600
        )
    with Session(engine) as db:
        assert db.get(Experience, first_id).created_at == db.get(Experience, second.id).created_at
        outcome = db.get(LifecycleOutcome, browser_id)
        assert outcome.experience_id == second.id
        assert outcome.operation_id == db.get(VmSlot, 1).reset_operation_id
    with write_session(engine) as db:
        end_experience(db, db.get(BrowserSession, browser_id), first_lease, "end-first", NOW, 600)
    with Session(engine) as db:
        assert db.get(LifecycleOutcome, browser_id).experience_id == second.id


def test_retry_outcome_tracks_new_operation_even_in_same_second(lifecycle):
    engine, options, _, agent, service = lifecycle
    browser_id, experience_id, lease = prepare(engine)
    with write_session(engine) as db:
        end_experience(db, db.get(BrowserSession, browser_id), lease, "end", NOW, 600)
    old_id = operation_for(engine)[1]
    agent.status = "FAILED"
    service.step(screens_drained=True)
    new_operation = request_retry(engine, options, NOW)
    with Session(engine) as db:
        outcome = db.get(LifecycleOutcome, browser_id)
        assert outcome.experience_id == experience_id
        assert outcome.operation_id == new_operation.id != old_id


def test_migration_preserves_populated_old_state_and_roundtrips(settings):
    config = migration_config(settings)
    command.upgrade(config, "0002_sessions")
    engine = build_engine(settings)
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE vm_slots SET state='ERROR'"))
        command.upgrade(config, "head")
        command.check(config)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT state FROM vm_slots")) == "ERROR"
            assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
        command.downgrade(config, "0002_sessions")
        command.upgrade(config, "head")
        command.check(config)
        browser_id, experience_id, lease_id = prepare(engine)
        with write_session(engine) as db:
            end_experience(db, db.get(BrowserSession, browser_id), lease_id, "end", NOW, 600)
        # Exercise removal while every new table/FK actually contains data.
        command.downgrade(config, "0002_sessions")
        command.upgrade(config, "head")
        with Session(engine) as db:
            assert db.get(VmSlot, 1).current_experience_id == experience_id
            assert db.get(Experience, experience_id).status == "ENDED"
            assert db.scalar(select(LifecycleOperation)) is None
        command.check(config)
    finally:
        engine.dispose()
