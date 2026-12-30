import asyncio
import time
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy.orm import Session

import app.desktop_bridge as bridge
import app.security as security
from app.database import build_engine, migration_config
from app.errors import ApiError
from app.lifecycle import LifecycleService
from app.models import BrowserSession, Experience, VmSlot
from app.security import require_desktop_lease


@pytest.fixture
def active_lease(settings):
    command.upgrade(migration_config(settings), "head")
    engine = build_engine(settings)
    browser_id, session_id, lease_id = (str(uuid4()) for _ in range(3))
    now = int(time.time())
    try:
        with Session(engine) as db, db.begin():
            db.add(
                BrowserSession(
                    id=browser_id,
                    token_hash="0" * 64,
                    csrf_token="c" * 64,
                    created_at=now,
                    expires_at=now + 3600,
                )
            )
            db.flush()
            db.add(
                Experience(
                    id=session_id,
                    browser_session_id=browser_id,
                    lease_id=lease_id,
                    scenario="incident-response",
                    status="ACTIVE",
                    created_at=now,
                    preparation_deadline=now + 60,
                    expires_at=now + 1200,
                    disconnect_deadline=now + 60,
                )
            )
            db.flush()
            slot = db.get(VmSlot, 1)
            slot.state, slot.current_experience_id = "ACTIVE", session_id
        yield engine, browser_id, session_id, lease_id, now
    finally:
        engine.dispose()


@pytest.mark.parametrize("expired", ["grace", "lease", "browser"])
def test_expired_connection_cannot_be_revived_before_worker_tick(active_lease, expired):
    engine, browser_id, session_id, lease_id, now = active_lease
    with Session(engine) as db, db.begin():
        row = db.get(Experience, session_id)
        if expired == "browser":
            db.get(BrowserSession, browser_id).expires_at = now - 1
        elif expired == "lease":
            row.expires_at = now - 1
        else:
            row.disconnect_deadline = now - 1
    with Session(engine) as db, pytest.raises(ApiError) as error:
        require_desktop_lease(
            db, db.get(BrowserSession, browser_id), lease_id, now, grace_seconds=60
        )
    assert error.value.status_code == (401 if expired == "browser" else 403)
    with pytest.raises(ApiError) as error:
        bridge.connection_presence(engine, lease_id, True, 60)
    assert error.value.status_code == (401 if expired == "browser" else 403)
    with Session(engine) as db:
        assert db.get(Experience, session_id).disconnect_deadline is not None


def test_grace_expiring_after_auth_is_rechecked_under_presence_write_lock(
    active_lease, monkeypatch
):
    engine, browser_id, session_id, lease_id, now = active_lease
    with Session(engine) as db:
        require_desktop_lease(
            db, db.get(BrowserSession, browser_id), lease_id, now, grace_seconds=60
        )
    monkeypatch.setattr(bridge, "timestamp", lambda: now + 61)
    with pytest.raises(ApiError) as error:
        bridge.connection_presence(engine, lease_id, True, 60)
    assert error.value.status_code == 403
    with Session(engine) as db:
        assert db.get(Experience, session_id).disconnect_deadline == now + 60


def test_stale_heartbeat_cannot_be_revived_by_new_websocket_before_worker_tick(
    active_lease, monkeypatch
):
    engine, browser_id, session_id, lease_id, now = active_lease
    with Session(engine) as db, db.begin():
        experience = db.get(Experience, session_id)
        experience.disconnect_deadline = None
        experience.last_heartbeat_at = now - 60
    monkeypatch.setattr(bridge, "timestamp", lambda: now)
    with Session(engine) as db, pytest.raises(ApiError) as error:
        require_desktop_lease(
            db, db.get(BrowserSession, browser_id), lease_id, now, grace_seconds=60
        )
    assert error.value.status_code == 403
    with pytest.raises(ApiError) as error:
        bridge.connection_presence(engine, lease_id, True, 60)
    assert error.value.status_code == 403
    with Session(engine) as db:
        assert db.get(Experience, session_id).last_heartbeat_at == now - 60


@pytest.mark.parametrize("grace", [10, 15, 60])
def test_short_disconnect_grace_does_not_expire_healthy_heartbeat(
    active_lease, settings, monkeypatch, grace
):
    engine, browser_id, session_id, lease_id, now = active_lease
    configured = settings.model_copy(
        update={"reconnect_grace_seconds": grace, "heartbeat_timeout_seconds": 60}
    )
    clock = [now + 15]
    monkeypatch.setattr(bridge, "timestamp", lambda: clock[0])
    monkeypatch.setattr(security, "timestamp", lambda: clock[0])
    with Session(engine) as db, db.begin():
        row = db.get(Experience, session_id)
        row.disconnect_deadline = None
        row.last_heartbeat_at = now
    service = LifecycleService(engine, configured, None, clock=lambda: clock[0])
    with Session(engine) as db:
        row = db.get(Experience, session_id)
        assert service._expired_reason(db, row, clock[0]) is None
        require_desktop_lease(
            db,
            db.get(BrowserSession, browser_id),
            lease_id,
            clock[0],
            grace_seconds=grace,
            heartbeat_timeout_seconds=60,
        )
    bridge.connection_presence(engine, lease_id, True, grace, heartbeat_timeout=60)
    with Session(engine) as db:
        assert db.get(Experience, session_id).last_heartbeat_at == now + 15
    clock[0] = now + 74
    with Session(engine) as db:
        row = db.get(Experience, session_id)
        assert service._expired_reason(db, row, clock[0]) is None
        require_desktop_lease(
            db,
            db.get(BrowserSession, browser_id),
            lease_id,
            clock[0],
            grace_seconds=grace,
            heartbeat_timeout_seconds=60,
        )
    clock[0] = now + 75
    with Session(engine) as db:
        assert service._expired_reason(db, db.get(Experience, session_id), clock[0]) == (
            "RECONNECT_TIMEOUT"
        )
        with pytest.raises(ApiError):
            require_desktop_lease(
                db,
                db.get(BrowserSession, browser_id),
                lease_id,
                clock[0],
                grace_seconds=grace,
                heartbeat_timeout_seconds=60,
            )
    with pytest.raises(ApiError):
        bridge.connection_presence(engine, lease_id, True, grace, heartbeat_timeout=60)


def test_late_proxy_close_does_not_restart_expired_heartbeat_grace(active_lease, monkeypatch):
    engine, _, session_id, lease_id, now = active_lease
    with Session(engine) as db, db.begin():
        experience = db.get(Experience, session_id)
        experience.disconnect_deadline = None
        experience.last_heartbeat_at = now - 60
    monkeypatch.setattr(bridge, "timestamp", lambda: now + 1)
    bridge.connection_presence(engine, lease_id, False, 60, disconnected_at=now + 1)
    with Session(engine) as db:
        assert db.get(Experience, session_id).disconnect_deadline == now
    with pytest.raises(ApiError) as error:
        bridge.connection_presence(engine, lease_id, True, 60)
    assert error.value.status_code == 403


def test_failed_or_duplicate_disconnect_does_not_extend_grace(active_lease, monkeypatch):
    engine, _, session_id, lease_id, now = active_lease
    bridge.connection_presence(engine, lease_id, True, 60)
    with Session(engine) as db:
        assert db.get(Experience, session_id).disconnect_deadline is None
    monkeypatch.setattr(bridge, "timestamp", lambda: now + 1)
    bridge.connection_presence(engine, lease_id, False, 60)
    monkeypatch.setattr(bridge, "timestamp", lambda: now + 100)
    bridge.connection_presence(engine, lease_id, False, 60)
    with pytest.raises(ApiError):
        bridge.connection_presence(engine, lease_id, True, 60)
    bridge.connection_presence(engine, lease_id, False, 60)
    with Session(engine) as db:
        assert db.get(Experience, session_id).disconnect_deadline == now + 61


class FakeWebSocket:
    def __init__(self):
        self.closing = asyncio.Event()
        self.may_close = asyncio.Event()
        self.closed = False

    async def close(self, **_kwargs):
        self.closing.set()
        await self.may_close.wait()
        self.closed = True


class FakeWriter:
    def __init__(self, *, normal_close=True, abort_closes=True):
        self.closed = asyncio.Event()
        self.normal_close, self.abort_closes = normal_close, abort_closes
        self.transport = self
        self.aborted = False

    def close(self):
        if self.normal_close:
            self.closed.set()

    async def wait_closed(self):
        await self.closed.wait()

    def abort(self):
        self.aborted = True
        if self.abort_closes:
            self.closed.set()


@pytest.fixture
def short_close_deadlines(monkeypatch):
    for name in ("TCP_CLOSE_TIMEOUT", "TCP_ABORT_TIMEOUT", "WEBSOCKET_CLOSE_TIMEOUT"):
        monkeypatch.setattr(bridge, name, 0.02)


@pytest.mark.parametrize("blocked_side", ["tcp", "websocket"])
def test_task_completion_is_not_proof_of_connection_drain(short_close_deadlines, blocked_side):
    async def scenario():
        socket = FakeWebSocket()
        writer = FakeWriter(normal_close=blocked_side != "tcp", abort_closes=False)
        if blocked_side != "websocket":
            socket.may_close.set()
        connection = bridge.DesktopConnection(socket, "lease", asyncio.current_task())
        await bridge.close_transport(socket, connection, writer, [])
        connection.done.set()
        registry = bridge.DesktopRegistry()
        registry.connection = connection
        assert await registry.drain() is False
        assert registry.blocked is True
        assert connection.drained is False
        if blocked_side == "tcp":
            assert writer.aborted is True
            assert connection.websocket_closed is True
        else:
            assert connection.tcp_closed is True
        await asyncio.sleep(0)

    asyncio.run(scenario())


def test_blocked_tcp_flush_is_aborted_and_confirmed_before_drain(short_close_deadlines):
    async def scenario():
        socket = FakeWebSocket()
        socket.may_close.set()
        writer = FakeWriter(normal_close=False, abort_closes=True)
        connection = bridge.DesktopConnection(socket, "lease", asyncio.current_task())
        await bridge.close_transport(socket, connection, writer, [])
        connection.done.set()
        registry = bridge.DesktopRegistry()
        registry.connection = connection
        assert writer.aborted is True
        assert connection.drained is True
        assert await registry.drain() is True

    asyncio.run(scenario())


def test_cancellation_cannot_skip_transport_cleanup():
    async def scenario():
        socket = FakeWebSocket()
        writer = FakeWriter()
        connection = bridge.DesktopConnection(socket, "lease", asyncio.current_task())
        cleanup = asyncio.create_task(
            bridge.finish_critical(bridge.close_transport(socket, connection, writer, []))
        )
        await asyncio.wait_for(socket.closing.wait(), timeout=1)
        cleanup.cancel()
        socket.may_close.set()
        await asyncio.wait_for(cleanup, timeout=1)
        assert connection.drained is True
        assert writer.closed.is_set() and socket.closed

    asyncio.run(scenario())
