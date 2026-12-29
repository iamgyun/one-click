"""Regressions for TCP reset feedback on the desktop bridge."""

import asyncio
import socket
import struct
import sys
from contextlib import suppress

import pytest

from app import desktop_bridge as bridge


class ClosedWebSocket:
    def __init__(self):
        self.closed = False

    async def close(self, **_kwargs):
        self.closed = True


def test_peer_reset_is_confirmed_closed_and_allows_registry_replacement():
    async def scenario():
        writer = None
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.setblocking(False)
            opening = asyncio.create_task(asyncio.open_connection(*listener.getsockname()))
            peer, _ = await asyncio.wait_for(
                asyncio.get_running_loop().sock_accept(listener), timeout=2
            )
            try:
                reader, writer = await asyncio.wait_for(opening, timeout=2)
                transport_socket = writer.get_extra_info("socket")
                # Windows uses two shorts; POSIX uses two ints for struct linger.
                linger = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)
                peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                peer.close()
                with pytest.raises(ConnectionResetError):
                    await asyncio.wait_for(reader.read(1), timeout=2)
                with pytest.raises(ConnectionResetError):
                    await asyncio.wait_for(writer.wait_closed(), timeout=2)
                assert transport_socket.fileno() == -1

                websocket = ClosedWebSocket()
                connection = bridge.DesktopConnection(websocket, "lease", asyncio.current_task())
                await bridge.close_transport(websocket, connection, writer, [])
                connection.done.set()
                registry = bridge.DesktopRegistry()
                registry.connection = connection
                assert connection.tcp_closed is True
                assert websocket.closed is True
                assert await registry.drain() is True

                await registry.allow()
                replacement = await registry.attach(ClosedWebSocket(), "lease")
                assert replacement is not None
                assert replacement is not connection
            finally:
                peer.close()
                if not opening.done():
                    opening.cancel()
                    with suppress(asyncio.CancelledError):
                        await opening
                if writer is not None:
                    writer.close()
                    with suppress(ConnectionResetError):
                        await asyncio.wait_for(writer.wait_closed(), timeout=2)

    asyncio.run(scenario())
