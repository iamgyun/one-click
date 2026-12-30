import pytest
from fastapi.testclient import TestClient
from test_lifecycle_api import ORIGIN, FakeAgent, vm_state, wait_for
from test_lifecycle_api import lifecycle_settings as lifecycle_settings

from app.application import create_app
from app.runtime_lock import RuntimeLock


def test_unconfirmed_shutdown_retains_runtime_ownership(lifecycle_settings):
    app = create_app(lifecycle_settings, agent_client=FakeAgent())

    async def failed_drain():
        return False

    try:
        with pytest.raises(RuntimeError, match="Desktop shutdown was not confirmed"):
            with TestClient(app, base_url=ORIGIN) as client:
                wait_for(lambda: vm_state(client) == "READY")
                app.state.desktop_registry.drain = failed_drain
        other = RuntimeLock(lifecycle_settings.database_path)
        with pytest.raises(RuntimeError, match="Another API runtime"):
            other.acquire()
    finally:
        # Test-only cleanup; production recovery requires the old process to exit.
        app.state.runtime_lock.release()
