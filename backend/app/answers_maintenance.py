"""Bounded retention for game answers; never create or migrate a database here."""

import asyncio
import logging
from contextlib import suppress

from app.answers_service import cleanup_answers
from app.database import database_is_ready

logger = logging.getLogger(__name__)


async def cleanup_if_ready(state) -> None:
    ready = await asyncio.to_thread(
        database_is_ready, state.engine, state.settings, state.expected_schema_heads
    )
    if ready:
        await asyncio.to_thread(cleanup_answers, state.engine, settings=state.settings)


async def run_answers_maintenance(state, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        with suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=60)
        if stopping.is_set():
            return
        try:
            await cleanup_if_ready(state)
        except Exception as exc:
            logger.error("Answer retention iteration failed (%s)", type(exc).__name__)
