"""Replacement close frames remain distinct from ordinary disconnects."""

import asyncio
import queue
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_desktop_bridge import BANNER, connect, peer
from test_desktop_safety import FakeWriter
from test_lifecycle_api import ORIGIN, FakeAgent, begin, bootstrap, vm_state, wait_for
from test_lifecycle_api import lifecycle_settings as lifecycle_settings

import app.desktop_bridge as bridge
from app.application import create_app


class RecordedSocket:
    def __init__(self):
        self.closes = []

    async def close(self, *, code, reason=""):
        self.closes.append((code, reason))


@pytest.mark.parametrize(
    "cause,expected",
    [
        ("replacement", (4001, "DESKTOP_REPLACED")),
        ("drain", (1000, "")),
        ("already-stopped", (1000, "")),
        ("already-disconnected", (1000, "")),
        ("different-lease", (1000, "")),
        ("already-done", (1000, "")),
    ],
)
def test_only_live_same_lease_takeover_is_reported_as_replacement(cause, expected):
    async def scenario():
        socket = RecordedSocket()
        registry = bridge.DesktopRegistry()
        await registry.allow()
        connection = await registry.attach(socket, "lease")
        if cause == "already-stopped":
            connection.stop.set()
        elif cause == "already-disconnected":
            connection.mark_disconnected()

        async def serving():
            await connection.stop.wait()
            await bridge.close_transport(socket, connection, None, [])
            connection.done.set()

        if cause == "already-done":
            await bridge.close_transport(socket, connection, None, [])
            connection.done.set()
        else:
            connection.task = asyncio.create_task(serving())
        if cause == "drain":
            assert await registry.drain()
        else:
            assert await registry.attach(
                RecordedSocket(), "different" if cause == "different-lease" else "lease"
            )
        if cause != "already-done":
            await connection.task
        assert socket.closes == [expected]

    asyncio.run(scenario())


def test_cleanup_in_progress_retains_its_original_close_cause():
    async def scenario():
        socket = RecordedSocket()
        registry = bridge.DesktopRegistry()
        await registry.allow()
        connection = await registry.attach(socket, "lease")
        closing = asyncio.Event()

        class BlockedWriter(FakeWriter):
            def close(self):
                closing.set()

        writer = BlockedWriter(normal_close=False)

        async def cleanup():
            await bridge.close_transport(socket, connection, writer, [])
            connection.done.set()

        connection.task = asyncio.create_task(cleanup())
        await asyncio.wait_for(closing.wait(), timeout=1)
        replacing = asyncio.create_task(registry.attach(RecordedSocket(), "lease"))
        await asyncio.wait_for(connection.stop.wait(), timeout=1)
        writer.closed.set()
        assert await asyncio.wait_for(replacing, timeout=1)
        await connection.task
        assert socket.closes == [(1000, "")]

    asyncio.run(scenario())


def test_registered_connection_replaced_before_accept_receives_close_frame(
    lifecycle_settings, monkeypatch
):
    with peer() as upstream:
        settings = lifecycle_settings.model_copy(update={"vnc_port": upstream.port})
        app = create_app(settings, agent_client=FakeAgent())
        waiting = threading.Event()
        outcome = queue.Queue()
        with TestClient(app, base_url=ORIGIN) as client:
            wait_for(lambda: vm_state(client) == "READY")
            headers = bootstrap(client)
            active = begin(client, headers)
            registry = app.state.desktop_registry
            original = registry.connect

            async def pending_first(connection, *args):
                if not waiting.is_set():
                    waiting.set()
                    await connection.stop.wait()
                    return False
                return await original(connection, *args)

            monkeypatch.setattr(registry, "connect", pending_first)

            def pending_tab():
                try:
                    with connect(client, headers, active["lease_id"]) as socket:
                        with pytest.raises(WebSocketDisconnect) as closed:
                            socket.receive_bytes()
                        outcome.put((closed.value.code, closed.value.reason))
                except BaseException as exc:
                    outcome.put(exc)

            previous = threading.Thread(target=pending_tab)
            previous.start()
            try:
                assert waiting.wait(timeout=2)
                with connect(client, headers, active["lease_id"]) as replacement:
                    assert replacement.receive_bytes() == BANNER
                    previous.join(timeout=2)
                    assert not previous.is_alive()
                    assert outcome.get(timeout=1) == (4001, "DESKTOP_REPLACED")
                    replacement.send_bytes(b"active-replacement")
                    assert replacement.receive_bytes() == b"active-replacement"
                    current = client.get("/api/session/current", headers=headers).json()["session"]
                    assert current["expires_at"] == active["expires_at"]
            finally:
                # app shutdown drains a pending tab even if an assertion fails.
                client.portal.call(registry.drain)
                previous.join(timeout=2)
                assert not previous.is_alive()
