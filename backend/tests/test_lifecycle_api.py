import threading
from datetime import datetime
from time import monotonic, sleep, time
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.application import create_app
from app.config import Settings
from app.database import migration_config
from app.models import Experience, VmSlot
from app.session_service import write_session

ORIGIN = "https://testserver"
COOKIE_NAME = "oneclick_session"


class FakeAgent:
    """A deterministic host protocol fake; never runs VM commands."""

    def __init__(self, *, complete=True, on_reset=None):
        self.complete = complete
        self.fail = False
        self.on_reset = on_reset
        self.reset_ids = []
        self.poll_ids = []
        self._lock = threading.Lock()

    def health(self):
        return {
            "ok": True,
            "vm_running": True,
            "vnc_ready": True,
            "app_ready": True,
            "vm_ready": True,
        }

    def reset(self, operation_id):
        if self.on_reset:
            self.on_reset(operation_id)
        with self._lock:
            self.reset_ids.append(operation_id)
        return {"operation_id": operation_id, "status": "RUNNING", "ready": False}

    def operation(self, operation_id):
        with self._lock:
            self.poll_ids.append(operation_id)
            if self.fail:
                return {
                    "operation_id": operation_id,
                    "status": "FAILED",
                    "ready": False,
                    "error": "READY_TIMEOUT",
                }
            return {
                "operation_id": operation_id,
                "status": "SUCCEEDED" if self.complete else "RUNNING",
                "ready": self.complete,
            }


def wait_for(predicate, *, timeout=5):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        result = predicate()
        if result:
            return result
        sleep(0.01)
    raise AssertionError("Timed out waiting for a lifecycle state")


def vm_state(client):
    response = client.get("/api/availability")
    assert response.status_code == 200, response.text
    return response.json()["state"]


def bootstrap(client):
    client.cookies.clear()
    response = client.post("/api/browser-session", headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
    return {
        "Origin": ORIGIN,
        "X-CSRF-Token": response.json()["csrf_token"],
        "Cookie": f"{COOKIE_NAME}={client.cookies.get(COOKIE_NAME)}",
    }


def begin(client, headers, *, key=None):
    response = client.post(
        "/api/session/start",
        headers={**headers, "Idempotency-Key": key or str(uuid4())},
        json={"scenario": "incident-response"},
    )
    assert response.status_code == 202, response.text
    session = response.json()["session"]

    def active():
        response = client.get("/api/session/current", headers=headers)
        assert response.status_code == 200, response.text
        current = response.json()["session"]
        return current if current and current["status"] == "ACTIVE" else None

    current = wait_for(active)
    assert current["lease_id"] == session["lease_id"]
    return current


def end(client, headers, lease_id, *, key="end-request"):
    return client.post(
        "/api/session/end",
        headers={**headers, "Idempotency-Key": key},
        json={"lease_id": lease_id},
    )


@pytest.fixture
def lifecycle_settings(settings):
    configured = Settings(
        _env_file=None,
        app_env="test",
        database_path=settings.database_path,
        public_origin=ORIGIN,
        lifecycle_enabled=True,
        lifecycle_poll_seconds=0.05,
        host_agent_base_url="http://127.0.0.1:9000",
        host_agent_token="synthetic-host-agent-token-at-least-32-characters",
    )
    command.upgrade(migration_config(configured), "head")
    return configured


def test_startup_requires_own_reset_completion_not_health(lifecycle_settings):
    agent = FakeAgent(complete=False)
    app = create_app(lifecycle_settings, agent_client=agent)
    with TestClient(app, base_url=ORIGIN) as client:
        wait_for(lambda: agent.reset_ids)
        assert vm_state(client) == "RESETTING"
        headers = bootstrap(client)
        denied = client.post(
            "/api/session/start",
            headers={**headers, "Idempotency-Key": "before-ready"},
            json={"scenario": "incident-response"},
        )
        assert denied.status_code == 409
        assert agent.health()["vm_ready"] is True
        sleep(0.1)
        assert vm_state(client) == "RESETTING"
        agent.complete = True
        wait_for(lambda: vm_state(client) == "READY")
        assert len(set(agent.reset_ids)) == 1
        assert agent.poll_ids and set(agent.poll_ids) == set(agent.reset_ids)


def test_active_deadline_is_twenty_minutes_and_refresh_does_not_extend(lifecycle_settings):
    app = create_app(lifecycle_settings, agent_client=FakeAgent())
    with TestClient(app, base_url=ORIGIN) as client:
        wait_for(lambda: vm_state(client) == "READY")
        headers = bootstrap(client)
        before = int(time())
        active = begin(client, headers)
        expires = int(datetime.fromisoformat(active["expires_at"]).timestamp())
        assert before + 1200 <= expires <= int(time()) + 1200
        repeated = client.post(
            "/api/session/start",
            headers={**headers, "Idempotency-Key": "refresh"},
            json={"scenario": "incident-response"},
        )
        assert repeated.status_code == 200
        assert repeated.json()["session"] == active
        assert client.get("/api/session/current", headers=headers).json()["session"] == active


def test_desktop_heartbeat_requires_current_connected_owner_and_never_extends_lease(
    lifecycle_settings,
    monkeypatch,
):
    app = create_app(lifecycle_settings, agent_client=FakeAgent())
    with TestClient(app, base_url=ORIGIN) as client:
        wait_for(lambda: vm_state(client) == "READY")
        owner = bootstrap(client)
        active = begin(client, owner)
        stranger = bootstrap(client)
        path = "/api/session/heartbeat"
        body = {"lease_id": active["lease_id"]}

        # A screen must have opened first; browser polling alone is not presence.
        assert client.post(path, headers=owner, json=body).status_code == 409
        fixed_now = int(time())
        with write_session(app.state.engine) as db:
            experience = db.get(Experience, active["session_id"])
            experience.disconnect_deadline = None
            original_expiry = experience.expires_at
            previous_beat = fixed_now - 30
            experience.last_heartbeat_at = previous_beat

        assert client.post(path, headers=stranger, json=body).status_code == 403
        assert (
            client.post(
                path, headers={**owner, "Origin": "https://invalid.example"}, json=body
            ).status_code
            == 403
        )
        assert (
            client.post(path, headers={**owner, "X-CSRF-Token": "0" * 64}, json=body).status_code
            == 403
        )
        assert client.post(path, headers=owner, json={"lease_id": str(uuid4())}).status_code == 403
        monkeypatch.setattr("app.api.sessions.timestamp", lambda: fixed_now)
        beat = client.post(path, headers=owner, json=body)
        assert beat.status_code == 200 and beat.json() == {"ok": True}
        assert beat.headers["cache-control"] == "no-store"
        with Session(app.state.engine) as db:
            experience = db.get(Experience, active["session_id"])
            refreshed_at = experience.last_heartbeat_at
            assert refreshed_at > previous_beat
            assert refreshed_at == fixed_now
            assert experience.expires_at == original_expiry
            # The old heartbeat's reclaim time has passed, but the new one
            # keeps the same 20-minute lease active.
            assert (
                app.state.lifecycle_service._expired_reason(
                    db, experience, previous_beat + lifecycle_settings.heartbeat_timeout_seconds
                )
                is None
            )

        with write_session(app.state.engine) as db:
            experience = db.get(Experience, active["session_id"])
            experience.last_heartbeat_at = fixed_now - lifecycle_settings.heartbeat_timeout_seconds
        assert client.post(path, headers=owner, json=body).status_code == 403
        with Session(app.state.engine) as db:
            assert db.get(Experience, active["session_id"]).expires_at == original_expiry


def test_end_ownership_csrf_idempotency_and_past_lease_do_not_reset_new_user(lifecycle_settings):
    agent = FakeAgent()
    app = create_app(lifecycle_settings, agent_client=agent)
    with TestClient(app, base_url=ORIGIN) as client:
        wait_for(lambda: vm_state(client) == "READY")
        owner = bootstrap(client)
        first = begin(client, owner)
        stranger = bootstrap(client)
        assert end(client, stranger, first["lease_id"]).status_code in {403, 404}
        assert (
            end(client, {**owner, "X-CSRF-Token": "0" * 64}, first["lease_id"]).status_code == 403
        )
        assert (
            end(
                client, {**owner, "Origin": "https://invalid.example"}, first["lease_id"]
            ).status_code
            == 403
        )
        assert vm_state(client) == "ACTIVE"

        agent.complete = False
        accepted = end(client, owner, first["lease_id"])
        assert accepted.status_code == 202, accepted.text
        assert accepted.headers["cache-control"] == "no-store"
        repeated = end(client, owner, first["lease_id"])
        assert repeated.status_code == 200, repeated.text
        assert vm_state(client) == "RESETTING"
        conflicting = end(client, owner, str(uuid4()))
        assert conflicting.status_code == 409
        assert conflicting.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        agent.complete = True
        wait_for(lambda: vm_state(client) == "READY")

        second = begin(client, stranger)
        reset_ids = list(agent.reset_ids)
        stale = end(client, owner, first["lease_id"])
        assert stale.status_code in {200, 409}
        assert vm_state(client) == "ACTIVE"
        assert client.get("/api/session/current", headers=stranger).json()["session"] == second
        assert agent.reset_ids == reset_ids


def test_expiry_records_lifecycle_outcome_before_reassignment(lifecycle_settings):
    app = create_app(lifecycle_settings, agent_client=FakeAgent())
    with TestClient(app, base_url=ORIGIN) as client:
        wait_for(lambda: vm_state(client) == "READY")
        headers = bootstrap(client)
        active = begin(client, headers)
        with write_session(app.state.engine) as db:
            db.get(Experience, active["session_id"]).expires_at = int(time()) - 1
        wait_for(lambda: vm_state(client) == "READY")
        with Session(app.state.engine) as db:
            row = db.get(Experience, active["session_id"])
            assert row.status == "EXPIRED"
            assert row.ended_at is not None and row.end_reason
            assert db.get(VmSlot, 1).current_experience_id is None
        result = client.get("/api/session/result", headers=headers)
        assert result.status_code == 200, result.text
        assert result.json()["result"]["status"] == "interrupted"
        assert result.headers["cache-control"] == "no-store"


def test_failed_reset_never_allows_a_new_lease(lifecycle_settings):
    agent = FakeAgent()
    app = create_app(lifecycle_settings, agent_client=agent)
    with TestClient(app, base_url=ORIGIN) as client:
        wait_for(lambda: vm_state(client) == "READY")
        headers = bootstrap(client)
        active = begin(client, headers)
        agent.fail = True
        assert end(client, headers, active["lease_id"]).status_code == 202
        wait_for(lambda: vm_state(client) == "ERROR")
        denied = client.post(
            "/api/session/start",
            headers={**headers, "Idempotency-Key": "after-failed-reset"},
            json={"scenario": "incident-response"},
        )
        assert denied.status_code == 409
        result = client.get("/api/session/result", headers=headers)
        assert result.status_code == 200
        assert result.json()["result"]["status"] == "reset_failed"


def test_restart_terminates_old_session_and_resets_before_ready(lifecycle_settings):
    agent = FakeAgent()
    first_app = create_app(lifecycle_settings, agent_client=agent)
    with TestClient(first_app, base_url=ORIGIN) as first:
        wait_for(lambda: vm_state(first) == "READY")
        headers = bootstrap(first)
        active = begin(first, headers)
        initial_reset_ids = set(agent.reset_ids)

    agent.complete = False
    restarted_app = create_app(lifecycle_settings, agent_client=agent)
    with TestClient(restarted_app, base_url=ORIGIN) as restarted:
        wait_for(lambda: set(agent.reset_ids) != initial_reset_ids)
        assert vm_state(restarted) == "RESETTING"
        with Session(restarted_app.state.engine) as db:
            row = db.get(Experience, active["session_id"])
            assert row.status in {"ENDED", "EXPIRED"}
            assert row.end_reason == "SERVER_RESTARTED"
        agent.complete = True
        wait_for(lambda: vm_state(restarted) == "READY")
        assert restarted.get("/api/session/current", headers=headers).json()["session"] is None
