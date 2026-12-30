"""Cancellation and database-lock regressions for desktop presence."""

import asyncio
import sqlite3
import threading
from contextlib import closing, suppress
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams
from test_desktop_safety import FakeWriter
from test_desktop_safety import active_lease as active_lease

import app.desktop_bridge as bridge
from app.errors import ApiError
from app.lifecycle import LifecycleService
from app.lifecycle_worker import run_lifecycle
from app.models import BrowserSession, Experience
from app.security import require_desktop_lease


class Socket:
    def __init__(self, state, lease_id):
        self.app = SimpleNamespace(state=state)
        self.query_params = QueryParams({"lease_id": lease_id})
        self.scope = {"subprotocols": []}
        self.accepted = False

    async def accept(self, **_kwargs):
        self.accepted = True

    async def close(self, **_kwargs):
        pass


def test_cancelled_registration_settles_before_disconnect(active_lease, settings, monkeypatch):
    engine, _, experience_id, lease_id, now = active_lease
    entered, release, finished = (threading.Event() for _ in range(3))
    original = bridge.connection_presence
    clock = [now]

    def delayed_presence(*args, **kwargs):
        if args[2]:
            entered.set()
            assert release.wait(timeout=3)
        original(*args, **kwargs)
        if args[2]:
            finished.set()

    async def opening(*_args):
        return None, FakeWriter()

    monkeypatch.setattr(bridge, "connection_presence", delayed_presence)
    monkeypatch.setattr(bridge, "check_socket", lambda *_args: None)
    monkeypatch.setattr(bridge.asyncio, "open_connection", opening)
    monkeypatch.setattr(bridge, "timestamp", lambda: clock[0])

    async def scenario():
        registry = bridge.DesktopRegistry()
        await registry.allow()
        state = SimpleNamespace(
            engine=engine,
            settings=settings.model_copy(update={"lifecycle_enabled": True}),
            desktop_registry=registry,
            lifecycle_wakeup=asyncio.Event(),
        )
        websocket = Socket(state, lease_id)
        request = asyncio.create_task(bridge.desktop_socket(websocket))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            request.cancel()
            # The original implementation lets finally commit False before late True.
            await asyncio.sleep(0.05)
            clock[0] = now + 20
            release.set()
            with suppress(asyncio.CancelledError):
                await asyncio.wait_for(request, timeout=2)
            assert await asyncio.to_thread(finished.wait, 1)
            assert websocket.accepted is False
            with Session(engine) as db:
                assert db.get(Experience, experience_id).disconnect_deadline == now + 60
        finally:
            release.set()
            if not request.done():
                request.cancel()
                with suppress(asyncio.CancelledError):
                    await request

    asyncio.run(scenario())


def test_locked_disconnect_retries_original_deadline_before_worker_step(
    active_lease, settings, monkeypatch
):
    engine, _, experience_id, lease_id, now = active_lease
    bridge.connection_presence(engine, lease_id, True, 2)
    # Use a real SQLite exclusive lock, with a short busy timeout for this test.
    engine.dispose()

    @event.listens_for(engine, "connect")
    def short_busy_timeout(connection, _record):
        connection.execute("PRAGMA busy_timeout=20")

    clock = [now + 1]
    monkeypatch.setattr(bridge, "timestamp", lambda: clock[0])

    async def scenario():
        registry = bridge.DesktopRegistry()
        await registry.allow()
        connection = await registry.attach(None, lease_id)
        connection.tcp_closed = connection.websocket_closed = True
        with closing(sqlite3.connect(settings.database_path, autocommit=True)) as locking:
            locking.execute("BEGIN EXCLUSIVE")
            try:
                await registry.disconnect(connection, engine, 2)
            finally:
                locking.execute("ROLLBACK")
        connection.done.set()
        with Session(engine) as db:
            assert db.get(Experience, experience_id).disconnect_deadline is None
        clock[0] = now + 10
        stopping = asyncio.Event()
        service = LifecycleService(engine, settings, None, clock=lambda: clock[0])

        class Once:
            snapshot_state = service.snapshot_state

            def step(self, **kwargs):
                service.step(**kwargs)
                stopping.set()

        state = SimpleNamespace(
            engine=engine,
            settings=settings.model_copy(update={"reconnect_grace_seconds": 2}),
            desktop_registry=registry,
            lifecycle_wakeup=asyncio.Event(),
            lifecycle_service=Once(),
        )
        await asyncio.wait_for(run_lifecycle(state, stopping), timeout=2)
        with Session(engine) as db:
            row = db.get(Experience, experience_id)
            assert row.status == "EXPIRED"
            assert row.end_reason == "RECONNECT_TIMEOUT"

    asyncio.run(scenario())


@pytest.mark.parametrize("reconnect_after", [1, 10])
def test_reconnect_observes_pending_disconnect(active_lease, monkeypatch, reconnect_after):
    engine, _, experience_id, lease_id, now = active_lease
    bridge.connection_presence(engine, lease_id, True, 2)
    original = bridge.connection_presence
    clock = [now + 1]
    fail = [True]
    monkeypatch.setattr(bridge, "timestamp", lambda: clock[0])

    def temporary_failure(*args, **kwargs):
        if fail[0]:
            raise ApiError(503, "DATABASE_UNAVAILABLE", "temporary")
        return original(*args, **kwargs)

    monkeypatch.setattr(bridge, "connection_presence", temporary_failure)

    async def scenario():
        registry = bridge.DesktopRegistry()
        await registry.allow()
        old = await registry.attach(None, lease_id)
        old.tcp_closed = old.websocket_closed = True
        await registry.disconnect(old, engine, 2)
        old.done.set()
        clock[0] = now + 1 + reconnect_after
        replacement = await registry.attach(None, lease_id)
        fail[0] = False
        if reconnect_after >= 2:
            with pytest.raises(ApiError) as error:
                await registry.connect(replacement, engine, 2)
            assert error.value.status_code == 403
        else:
            assert await registry.connect(replacement, engine, 2)
        with Session(engine) as db:
            assert db.get(Experience, experience_id).disconnect_deadline == (
                now + 3 if reconnect_after >= 2 else None
            )

    asyncio.run(scenario())


def test_stale_disconnect_cannot_change_replacement_presence(active_lease, monkeypatch):
    engine, _, experience_id, lease_id, now = active_lease
    monkeypatch.setattr(bridge, "timestamp", lambda: now)

    async def scenario():
        registry = bridge.DesktopRegistry()
        await registry.allow()
        old = await registry.attach(None, lease_id)
        assert await registry.connect(old, engine, 60)
        old.tcp_closed = old.websocket_closed = True
        await registry.disconnect(old, engine, 60)
        old.done.set()
        replacement = await registry.attach(None, lease_id)
        assert await registry.connect(replacement, engine, 60)
        await registry.disconnect(old, engine, 60)
        await registry.flush_disconnects(engine, 60)
        with Session(engine) as db:
            assert db.get(Experience, experience_id).disconnect_deadline is None

    asyncio.run(scenario())


def test_replacement_persists_detected_grace_before_slow_tcp_close(
    active_lease, settings, monkeypatch
):
    engine, _, experience_id, lease_id, now = active_lease
    clock = [now]
    monkeypatch.setattr(bridge, "timestamp", lambda: clock[0])
    bridge.connection_presence(engine, lease_id, True, 60)
    with Session(engine) as db, db.begin():
        row = db.get(Experience, experience_id)
        row.last_heartbeat_at = now - 59
        original_expiry = row.expires_at

    async def scenario():
        registry = bridge.DesktopRegistry()
        await registry.allow()
        old = await registry.attach(None, lease_id)
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow_close(connection, *, replacement=False):
            assert connection is old and replacement
            entered.set()
            await release.wait()
            connection.tcp_closed = connection.websocket_closed = True
            connection.done.set()
            return True

        monkeypatch.setattr(registry, "_stop", slow_close)
        handoff = asyncio.create_task(registry.attach(None, lease_id, engine, 60, 60))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            with Session(engine) as db:
                row = db.get(Experience, experience_id)
                assert row.disconnect_deadline == now + 60
                assert old.replaced is True
            # The stale open-socket deadline (last beat + 60) passes while
            # TCP is still closing. The detected disconnect grace must win.
            clock[0] = now + 2
            service = LifecycleService(engine, settings, None, clock=lambda: clock[0])
            service.step()
            with Session(engine) as db:
                assert db.get(Experience, experience_id).status == "ACTIVE"
            release.set()
            replacement = await asyncio.wait_for(handoff, timeout=2)
            assert replacement is not None
            assert await registry.connect(replacement, engine, 60, 60)
            with Session(engine) as db:
                row = db.get(Experience, experience_id)
                assert row.status == "ACTIVE"
                assert row.disconnect_deadline is None
                assert row.expires_at == original_expiry
        finally:
            release.set()
            if not handoff.done():
                handoff.cancel()
                with suppress(asyncio.CancelledError):
                    await handoff

    asyncio.run(scenario())


def test_normal_eof_persists_detected_grace_before_slow_tcp_close(
    active_lease, settings, monkeypatch
):
    engine, browser_id, experience_id, lease_id, now = active_lease
    clock = [now]
    monkeypatch.setattr(bridge, "timestamp", lambda: clock[0])
    monkeypatch.setattr(bridge, "check_socket", lambda *_args: None)

    async def scenario():
        eof = asyncio.Event()
        accepted = asyncio.Event()
        closing = asyncio.Event()
        release = asyncio.Event()

        class Reader:
            async def read(self, _size):
                await eof.wait()
                return b""

        class TestSocket(Socket):
            async def accept(self, **kwargs):
                await super().accept(**kwargs)
                accepted.set()

            async def receive(self):
                await asyncio.Event().wait()

        async def opening(*_args):
            return Reader(), FakeWriter()

        async def slow_close(_websocket, connection, _writer, tasks):
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            closing.set()
            await release.wait()
            connection.tcp_closed = connection.websocket_closed = True

        monkeypatch.setattr(bridge.asyncio, "open_connection", opening)
        monkeypatch.setattr(bridge, "close_transport", slow_close)
        registry = bridge.DesktopRegistry()
        await registry.allow()
        configured = settings.model_copy(
            update={
                "lifecycle_enabled": True,
                "reconnect_grace_seconds": 60,
                "heartbeat_timeout_seconds": 60,
            }
        )
        state = SimpleNamespace(
            engine=engine,
            settings=configured,
            desktop_registry=registry,
            lifecycle_wakeup=asyncio.Event(),
        )
        request = asyncio.create_task(bridge.desktop_socket(TestSocket(state, lease_id)))
        try:
            await asyncio.wait_for(accepted.wait(), timeout=2)
            with Session(engine) as db, db.begin():
                row = db.get(Experience, experience_id)
                row.last_heartbeat_at = now - 59
                original_expiry = row.expires_at
            eof.set()
            await asyncio.wait_for(closing.wait(), timeout=2)
            with Session(engine) as db:
                assert db.get(Experience, experience_id).disconnect_deadline == now + 60
            clock[0] = now + 2
            LifecycleService(engine, configured, None, clock=lambda: clock[0]).step()
            with Session(engine) as db:
                row = db.get(Experience, experience_id)
                assert row.status == "ACTIVE"
                assert row.expires_at == original_expiry
                require_desktop_lease(
                    db,
                    db.get(BrowserSession, browser_id),
                    lease_id,
                    now + 59,
                    grace_seconds=60,
                    heartbeat_timeout_seconds=60,
                )
                with pytest.raises(ApiError):
                    require_desktop_lease(
                        db,
                        db.get(BrowserSession, browser_id),
                        lease_id,
                        now + 60,
                        grace_seconds=60,
                        heartbeat_timeout_seconds=60,
                    )
        finally:
            release.set()
            eof.set()
            if not request.done():
                await asyncio.wait_for(request, timeout=2)

    asyncio.run(scenario())
