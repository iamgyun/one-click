"""Owned binary WebSocket/TCP bridge; all controls drain before VM reset."""

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from uuid import UUID

from fastapi import APIRouter, WebSocket
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.errors import ApiError
from app.models import BrowserSession, Experience, VmSlot
from app.security import require_browser, require_desktop_lease, require_origin, timestamp
from app.session_service import write_session

router = APIRouter()
logger = logging.getLogger(__name__)
TCP_CLOSE_TIMEOUT = 2
TCP_ABORT_TIMEOUT = 0.5
WEBSOCKET_CLOSE_TIMEOUT = 1.5
TASK_CANCEL_TIMEOUT = 0.5
DESKTOP_REPLACED_CODE = 4001
DESKTOP_REPLACED_REASON = "DESKTOP_REPLACED"


@dataclass(eq=False)
class DesktopConnection:
    websocket: WebSocket
    lease_id: str
    task: asyncio.Task
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    tcp_closed: bool = False
    websocket_closed: bool = False
    disconnected_at: int | None = None
    replaced: bool = False

    def mark_disconnected(self) -> None:
        if self.disconnected_at is None:
            self.disconnected_at = timestamp()

    @property
    def drained(self) -> bool:
        return self.tcp_closed and self.websocket_closed


class DesktopRegistry:
    def __init__(self):
        self.blocked = True
        self.connection: DesktopConnection | None = None
        self.lock = asyncio.Lock()
        self.presence_lock = asyncio.Lock()
        self.pending_disconnects: dict[str, int] = {}

    async def _stop(self, connection: DesktopConnection, *, replacement: bool = False) -> bool:
        if (
            replacement
            and not connection.stop.is_set()
            and not connection.done.is_set()
            and not connection.websocket_closed
            and connection.disconnected_at is None
        ):
            connection.replaced = True
        connection.stop.set()
        try:
            await asyncio.wait_for(connection.done.wait(), timeout=5)
            return connection.drained
        except TimeoutError:
            connection.task.cancel()
            try:
                await asyncio.wait_for(connection.done.wait(), timeout=2)
                return connection.drained
            except TimeoutError:
                return False

    async def attach(
        self,
        websocket: WebSocket,
        lease_id: str,
        engine=None,
        grace: int = 60,
        heartbeat_timeout: int = 60,
    ) -> DesktopConnection | None:
        async with self.lock:
            if self.blocked:
                return None
            if self.connection:
                previous = self.connection
                replacement = previous.lease_id == lease_id
                if engine is not None:
                    # Record the *detection* instant before draining the old TCP
                    # connection. A slow close must not let the lifecycle tick
                    # mistake the prior heartbeat's age for an abandoned session.
                    replacing_live_socket = (
                        replacement
                        and not previous.stop.is_set()
                        and not previous.done.is_set()
                        and not previous.websocket_closed
                        and previous.disconnected_at is None
                    )
                    persisted = await self.disconnect(previous, engine, grace, heartbeat_timeout)
                    if not persisted:
                        await self._stop(previous, replacement=replacement)
                        self.blocked = True
                        return None
                    if replacing_live_socket:
                        previous.replaced = True
                if not await self._stop(previous, replacement=replacement):
                    self.blocked = True
                    return None
            connection = DesktopConnection(websocket, lease_id, asyncio.current_task())
            self.connection = connection
            return connection

    async def drain(self) -> bool:
        async with self.lock:
            self.blocked = True
            return not self.connection or await self._stop(self.connection)

    async def allow(self) -> None:
        async with self.lock:
            self.blocked = False

    async def _flush_disconnects(self, engine, grace: int, heartbeat_timeout: int) -> bool:
        for lease_id, disconnected_at in list(self.pending_disconnects.items()):
            try:
                await asyncio.to_thread(
                    connection_presence,
                    engine,
                    lease_id,
                    False,
                    grace,
                    disconnected_at=disconnected_at,
                    heartbeat_timeout=heartbeat_timeout,
                )
            except (SQLAlchemyError, ApiError) as exc:
                # Retain the original instant, including after the transport is drained.
                logger.warning("Desktop disconnect persistence deferred (%s)", type(exc).__name__)
                return False
            if self.pending_disconnects.get(lease_id) == disconnected_at:
                del self.pending_disconnects[lease_id]
        return True

    async def flush_disconnects(self, engine, grace: int, heartbeat_timeout: int = 60) -> bool:
        async with self.presence_lock:
            return await self._flush_disconnects(engine, grace, heartbeat_timeout)

    async def connect(
        self, connection: DesktopConnection, engine, grace: int, heartbeat_timeout: int = 60
    ) -> bool:
        async with self.presence_lock:
            # A reconnect must observe any prior disconnect before clearing its deadline.
            if not await self._flush_disconnects(engine, grace, heartbeat_timeout):
                raise ApiError(503, "DATABASE_UNAVAILABLE", "잠시 후 다시 시도해 주세요.")
            if (
                self.connection is not connection
                or connection.stop.is_set()
                or connection.disconnected_at is not None
            ):
                return False
            await asyncio.to_thread(
                connection_presence,
                engine,
                connection.lease_id,
                True,
                grace,
                heartbeat_timeout=heartbeat_timeout,
            )
            return True

    async def disconnect(
        self, connection: DesktopConnection, engine, grace: int, heartbeat_timeout: int = 60
    ) -> bool:
        connection.mark_disconnected()
        # attach waits for done, so an old handler cannot queue a write after replacement.
        if self.connection is not connection:
            return True
        previous = self.pending_disconnects.get(connection.lease_id, connection.disconnected_at)
        self.pending_disconnects[connection.lease_id] = min(previous, connection.disconnected_at)
        return await self.flush_disconnects(engine, grace, heartbeat_timeout)


def connection_presence(
    engine,
    lease_id: str,
    connected: bool,
    grace: int,
    *,
    disconnected_at: int | None = None,
    heartbeat_timeout: int = 60,
) -> None:
    with write_session(engine) as db:
        slot = db.get(VmSlot, 1)
        experience = (
            db.get(Experience, slot.current_experience_id) if slot.current_experience_id else None
        )
        current = (
            experience is not None
            and slot.state == experience.status == "ACTIVE"
            and experience.lease_id == lease_id
        )
        if connected:
            browser = db.get(BrowserSession, experience.browser_session_id) if experience else None
            now = timestamp()
            if browser is None or browser.expires_at <= now:
                raise ApiError(401, "AUTH_REQUIRED", "참가자 세션이 만료되었습니다.")
            if (
                not current
                or experience.expires_at is None
                or experience.expires_at <= now
                or (
                    experience.disconnect_deadline is not None
                    and experience.disconnect_deadline <= now
                )
                or (
                    experience.disconnect_deadline is None
                    and experience.last_heartbeat_at is not None
                    and experience.last_heartbeat_at + heartbeat_timeout <= now
                )
            ):
                raise ApiError(403, "DESKTOP_FORBIDDEN", "화면 연결 사용권이 만료되었습니다.")
            experience.disconnect_deadline = None
            experience.last_heartbeat_at = now
        elif current and experience.disconnect_deadline is None:
            # A failed reconnect must not move an already-expired grace deadline.
            stopped_at = timestamp() if disconnected_at is None else disconnected_at
            heartbeat_deadline = (
                experience.last_heartbeat_at + heartbeat_timeout
                if experience.last_heartbeat_at is not None
                else None
            )
            # If the proxy held a dead socket past its heartbeat deadline,
            # its eventual close must not grant another full grace period.
            experience.disconnect_deadline = (
                heartbeat_deadline
                if heartbeat_deadline is not None and heartbeat_deadline <= stopped_at
                else stopped_at + grace
            )


def check_socket(websocket: WebSocket, lease_id: str) -> None:
    require_origin(websocket)
    with Session(websocket.app.state.engine) as db:
        now = timestamp()
        browser = require_browser(db, websocket, now)
        require_desktop_lease(
            db,
            browser,
            lease_id,
            now,
            grace_seconds=websocket.app.state.settings.reconnect_grace_seconds,
            heartbeat_timeout_seconds=websocket.app.state.settings.heartbeat_timeout_seconds,
        )


async def relay(websocket: WebSocket, connection: DesktopConnection, settings) -> None:
    writer = None
    tasks = []
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(settings.vnc_host, settings.vnc_port), timeout=3
        )
        if connection.stop.is_set():
            return
        # The DB may have changed while connecting to VNC.
        await asyncio.to_thread(check_socket, websocket, connection.lease_id)
        if not await finish_critical(
            websocket.app.state.desktop_registry.connect(
                connection,
                websocket.app.state.engine,
                settings.reconnect_grace_seconds,
                settings.heartbeat_timeout_seconds,
            ),
            on_cancel=connection.mark_disconnected,
            propagate_cancel=True,
        ):
            return
        if connection.stop.is_set():
            return
        protocols = websocket.scope.get("subprotocols", [])
        await websocket.accept(subprotocol="binary" if "binary" in protocols else None)

        async def to_vnc():
            try:
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        connection.websocket_closed = True
                        return
                    payload = message.get("bytes")
                    if payload is None or len(payload) > 1024 * 1024:
                        return
                    writer.write(payload)
                    await asyncio.wait_for(writer.drain(), timeout=5)
            finally:
                connection.mark_disconnected()

        async def to_browser():
            try:
                while data := await reader.read(65536):
                    await asyncio.wait_for(websocket.send_bytes(data), timeout=5)
            finally:
                connection.mark_disconnected()

        async def authorization():
            try:
                while True:
                    await asyncio.sleep(settings.lifecycle_poll_seconds)
                    await asyncio.to_thread(check_socket, websocket, connection.lease_id)
            finally:
                connection.mark_disconnected()

        tasks = [
            asyncio.create_task(job())
            for job in (
                to_vnc,
                to_browser,
                authorization,
                connection.stop.wait,
            )
        ]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        connection.websocket_closed = True
    except Exception as exc:
        logger.info("Desktop stream closed (%s)", type(exc).__name__)
    finally:
        connection.mark_disconnected()
        try:
            # A normal EOF needs the same persisted grace as a tab replacement.
            # Record the first observed disconnect before bounded TCP cleanup,
            # which can outlive the previous heartbeat's deadline.
            await finish_critical(
                websocket.app.state.desktop_registry.disconnect(
                    connection,
                    websocket.app.state.engine,
                    settings.reconnect_grace_seconds,
                    settings.heartbeat_timeout_seconds,
                )
            )
        finally:
            await finish_critical(close_transport(websocket, connection, writer, tasks))


async def finish_critical(awaitable, *, on_cancel=None, propagate_cancel=False):
    """Finish bounded resource/DB cleanup even if the request task is cancelled."""
    task = asyncio.create_task(awaitable)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
            if on_cancel is not None:
                on_cancel()
            continue
    result = task.result()
    if cancelled and propagate_cancel:
        raise asyncio.CancelledError
    return result


def consume_result(task: asyncio.Task) -> None:
    with suppress(BaseException):
        task.result()


async def completed(task: asyncio.Task, timeout: float) -> bool:
    done, _ = await asyncio.wait((task,), timeout=timeout)
    if not done:
        return False
    try:
        task.result()
        return True
    except Exception, asyncio.CancelledError:
        return False


async def close_transport(websocket, connection, writer, tasks) -> None:
    # Preserve the cause even if another request arrives during bounded cleanup.
    replaced = connection.replaced
    for task in tasks:
        task.cancel()
        task.add_done_callback(consume_result)
    if tasks:
        await asyncio.wait(tasks, timeout=TASK_CANCEL_TIMEOUT)
    connection.tcp_closed = writer is None
    if writer is not None:
        closing = None
        transport_socket = None
        try:
            if hasattr(writer, "get_extra_info"):
                # Retain the socket: asyncio may clear transport metadata after connection_lost.
                transport_socket = writer.get_extra_info("socket")
            writer.close()
            closing = asyncio.create_task(writer.wait_closed())
            connection.tcp_closed = await completed(closing, TCP_CLOSE_TIMEOUT)
            if not connection.tcp_closed and not closing.done():
                # close() may still be flushing a blocked TCP write buffer.
                writer.transport.abort()
                connection.tcp_closed = await completed(closing, TCP_ABORT_TIMEOUT)
        except AttributeError, OSError, RuntimeError:
            connection.tcp_closed = False
        finally:
            if transport_socket is not None:
                with suppress(OSError):
                    # RST may make wait_closed raise even though the OS handle is gone.
                    connection.tcp_closed |= transport_socket.fileno() == -1
            if closing is not None and not closing.done():
                closing.cancel()
                closing.add_done_callback(consume_result)
    if not connection.websocket_closed:

        async def close_websocket():
            if (
                replaced
                and getattr(websocket, "application_state", None) == WebSocketState.CONNECTING
            ):
                # This connection already passed Origin/cookie/lease auth and attach.
                # Upgrade only to deliver the takeover cause; never relay VNC data.
                protocols = websocket.scope.get("subprotocols", [])
                await websocket.accept(subprotocol="binary" if "binary" in protocols else None)
            await websocket.close(
                code=DESKTOP_REPLACED_CODE if replaced else 1000,
                reason=DESKTOP_REPLACED_REASON if replaced else "",
            )

        closing = asyncio.create_task(close_websocket())
        connection.websocket_closed = await completed(closing, WEBSOCKET_CLOSE_TIMEOUT)
        if not closing.done():
            closing.cancel()
            closing.add_done_callback(consume_result)


@router.websocket("/ws/desktop")
async def desktop_socket(websocket: WebSocket):
    state = websocket.app.state
    connection = None
    try:
        pairs = list(websocket.query_params.multi_items())
        if len(pairs) != 1 or pairs[0][0] != "lease_id" or not state.settings.lifecycle_enabled:
            raise ApiError(403, "DESKTOP_FORBIDDEN", "Invalid desktop request.")
        lease_id = str(UUID(pairs[0][1]))
        await asyncio.to_thread(check_socket, websocket, lease_id)
        connection = await state.desktop_registry.attach(
            websocket,
            lease_id,
            state.engine,
            state.settings.reconnect_grace_seconds,
            state.settings.heartbeat_timeout_seconds,
        )
        if connection is None:
            raise ApiError(403, "DESKTOP_FORBIDDEN", "Desktop is resetting.")
        await relay(websocket, connection, state.settings)
    except Exception as exc:
        logger.info("Desktop handshake denied (%s)", type(exc).__name__)
        with suppress(RuntimeError):
            await websocket.close(code=1008)
    finally:
        if connection is not None:
            # Signal only after both TCP and WebSocket sides have finished closing.
            try:
                await finish_critical(
                    state.desktop_registry.disconnect(
                        connection,
                        state.engine,
                        state.settings.reconnect_grace_seconds,
                        state.settings.heartbeat_timeout_seconds,
                    )
                )
            finally:
                connection.done.set()
                state.lifecycle_wakeup.set()
