"""Exercise the merged host agent over HTTP using only a fake VM executor."""

import importlib.util
import sys
import threading
from pathlib import Path
from time import monotonic, sleep, time
from uuid import uuid4

from alembic import command
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import build_engine, migration_config
from app.host_agent import HostAgentClient
from app.lifecycle import LifecycleService, end_experience
from app.models import BrowserSession, Experience, VmSlot
from app.session_service import start_experience, write_session


class FakeVmrun:
    def __init__(self):
        self.running = True
        self.calls = []

    def is_running(self, *, timeout=None):
        self.calls.append("list")
        return self.running

    def stop(self):
        self.calls.append("stop")
        self.running = False

    def revert(self):
        self.calls.append("revert")
        self.running = False

    def start(self):
        self.calls.append("start")
        self.running = True


class FakeReadiness:
    def __init__(self, vmrun):
        self.vmrun = vmrun

    def observe(self, *, deadline=None):
        ready = self.vmrun.running
        return {
            "ok": True,
            "vm_running": ready,
            "vnc_ready": ready,
            "app_ready": ready,
            "vm_ready": ready,
        }


class FakeDrain:
    def preflight_blocker(self):
        return None

    def lease_blocker(self, *, deadline=None):
        return None


def load_merged_agent():
    path = Path(__file__).resolve().parents[2] / "vm-agent" / "agent.py"
    spec = importlib.util.spec_from_file_location("oneclick_merged_agent_contract", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def tick_until(service, state):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        service.step(screens_drained=True)
        if service.snapshot_state() == state:
            return
        sleep(0.01)
    raise AssertionError(f"Lifecycle did not reach {state}")


def test_merged_agent_http_contract_supports_complete_lifecycle_and_reset_retry(settings, tmp_path):
    module = load_merged_agent()
    executable = tmp_path / "synthetic-vmrun.exe"
    vmx = tmp_path / "synthetic-fixed.vmx"
    executable.touch()
    vmx.touch()
    token = "synthetic-merged-agent-credential-at-least-32-characters"
    config = module.Config(
        vmrun_path=executable,
        vmx_path=vmx,
        snapshot_name="clean",
        token=token,
        bind="127.0.0.1",
        port=0,
        db_path=tmp_path / "agent-operations.sqlite3",
        vnc_port=5903,
        ready_url="http://127.0.0.1:9999/ready",
        command_timeout=0.5,
        ready_timeout=1,
        poll_interval=0.01,
    )
    vmrun = FakeVmrun()
    agent = module.Agent(config, vmrun, FakeReadiness(vmrun), FakeDrain())
    server = module.make_server(("127.0.0.1", 0), agent)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    engine = None
    try:
        configured = Settings(
            _env_file=None,
            app_env="test",
            database_path=settings.database_path,
            lifecycle_enabled=True,
            host_agent_base_url=f"http://127.0.0.1:{server.server_port}",
            host_agent_token=token,
            host_agent_timeout_seconds=2,
        )
        command.upgrade(migration_config(configured), "head")
        engine = build_engine(configured)
        client = HostAgentClient(configured)
        service = LifecycleService(engine, configured, client)

        service.recover()
        with Session(engine) as db:
            first_id = db.get(VmSlot, 1).reset_operation_id
        service.step(screens_drained=False)
        assert not vmrun.calls
        tick_until(service, "READY")
        assert [call for call in vmrun.calls if call != "list"] == ["stop", "revert", "start"]
        assert client.health()["vm_ready"] is True
        retried = client.reset(first_id)
        assert retried == {"operation_id": first_id, "status": "SUCCEEDED", "ready": True}
        assert vmrun.calls.count("revert") == 1

        now = int(time())
        browser_id = str(uuid4())
        with write_session(engine) as db:
            browser = BrowserSession(
                id=browser_id,
                token_hash="a" * 64,
                csrf_token="b" * 64,
                created_at=now,
                expires_at=now + 3600,
            )
            db.add(browser)
            db.flush()
            experience, created = start_experience(
                db,
                browser,
                "incident-response",
                "start",
                now,
                configured.preparation_timeout_seconds,
            )
            assert created
            experience_id, lease_id = experience.id, experience.lease_id
        tick_until(service, "ACTIVE")
        with Session(engine) as db:
            active = db.get(Experience, experience_id)
            assert active.expires_at is not None
            assert now + 1200 <= active.expires_at <= int(time()) + 1200

        with write_session(engine) as db:
            ended, created = end_experience(
                db,
                db.get(BrowserSession, browser_id),
                lease_id,
                "end",
                int(time()),
                configured.reset_timeout_seconds,
            )
            assert created and ended.status == "ENDED"
        service.step(screens_drained=False)
        assert vmrun.calls.count("revert") == 1
        tick_until(service, "READY")
        with Session(engine) as db:
            slot = db.get(VmSlot, 1)
            second_id = slot.reset_operation_id
            assert second_id != first_id
            assert slot.current_experience_id is None
            assert db.get(Experience, experience_id).end_reason == "USER_ENDED"
        assert client.operation(second_id)["status"] == "SUCCEEDED"
        assert client.reset(second_id)["ready"] is True
        assert [call for call in vmrun.calls if call != "list"] == [
            "stop",
            "revert",
            "start",
            "stop",
            "revert",
            "start",
        ]
    finally:
        if engine is not None:
            engine.dispose()
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
        agent.close()
        assert not thread.is_alive()
