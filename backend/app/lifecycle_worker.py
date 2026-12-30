import asyncio
import logging
from contextlib import suppress

logger = logging.getLogger(__name__)


async def run_lifecycle(state, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        state.lifecycle_wakeup.clear()
        try:
            await state.desktop_registry.flush_disconnects(
                state.engine,
                state.settings.reconnect_grace_seconds,
                state.settings.heartbeat_timeout_seconds,
            )
            status = await asyncio.to_thread(state.lifecycle_service.snapshot_state)
            drained = await state.desktop_registry.drain() if status != "ACTIVE" else False
            await asyncio.to_thread(state.lifecycle_service.step, screens_drained=drained)
            status = await asyncio.to_thread(state.lifecycle_service.snapshot_state)
            if status == "ACTIVE":
                await state.desktop_registry.allow()
            else:
                await state.desktop_registry.drain()
        except Exception as exc:
            # The next iteration retries the same durable operation; never mark READY here.
            await state.desktop_registry.drain()
            logger.error("Lifecycle iteration failed (%s)", type(exc).__name__)
        with suppress(TimeoutError):
            await asyncio.wait_for(
                state.lifecycle_wakeup.wait(), timeout=state.settings.lifecycle_poll_seconds
            )
