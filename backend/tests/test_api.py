from concurrent.futures import ThreadPoolExecutor
import os
import signal
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.main import SESSION_PRUNE_BATCH, Settings, WebsockifyBridge, create_app


ORIGIN = "https://play.test"


class FakeAgent:
    def __init__(self):
        self.reset_ids = []
        self.ready = True
        self.fail_reset = False

    def health(self):
        return self.ready

    def reset(self, operation_id):
        self.reset_ids.append(operation_id)
        if self.fail_reset:
            return {"operation_id": operation_id, "status": "FAILED", "ready": False}
        return {"operation_id": operation_id, "status": "SUCCEEDED", "ready": True}

    def operation(self, operation_id):
        return {"operation_id": operation_id, "status": "SUCCEEDED", "ready": True}


class FakeBridge:
    def __init__(self, *, drain_ok=True):
        self.drain_ok = drain_ok
        self.drains = 0
        self.opens = 0
        self.running = False

    def drain(self):
        self.drains += 1
        self.running = False
        return self.drain_ok

    def open(self):
        self.opens += 1
        self.running = True
        return True

    def healthy(self):
        return self.running


class Clock:
    def __init__(self):
        self.value = 1_800_000_000

    def __call__(self):
        return self.value


class RfbStub:
    def __init__(self, banner=b"RFB 003.008\n"):
        self.banner = banner
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.listener.settimeout(0.2)
        self.port = self.listener.getsockname()[1]
        self.connections = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self):
        while not self.stop.is_set():
            try:
                connection, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connections.append(connection)
            try:
                connection.sendall(self.banner)
            except OSError:
                pass

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.stop.set()
        self.listener.close()
        for connection in self.connections:
            connection.close()
        self.thread.join(timeout=2)


def settings(path: Path, *, configured=True):
    return Settings(
        public_origin=ORIGIN,
        database_path=path,
        host_agent_base_url="http://agent.test" if configured else "",
        host_agent_token="agent-secret" if configured else "",
        vnc_host="100.100.100.1" if configured else "",
        vnc_password="demo-only" if configured else "",
        internal_auth_token="internal-secret" if configured else "",
        session_duration_seconds=30,
    )


def browser_session(client):
    response = client.post("/api/browser-session", headers={"Origin": ORIGIN})
    assert response.status_code == 200
    return response.json()["csrf_token"]


def post(client, path, csrf, *, key=None, body=None):
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    if key:
        headers["Idempotency-Key"] = key
    return client.post(path, headers=headers, json=body or {})


def test_single_vm_lease_auth_reset_and_stale_end():
    with TemporaryDirectory() as directory:
        fake_agent, fake_bridge, clock = FakeAgent(), FakeBridge(), Clock()
        app = create_app(
            settings(Path(directory) / "oneclick.sqlite3"),
            agent=fake_agent,
            bridge=fake_bridge,
            clock=clock,
            background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as owner:
            other = TestClient(app, base_url=ORIGIN)
            app.state.coordinator.tick()
            assert owner.get("/api/availability").json()["available"] is True
            owner_csrf = browser_session(owner)
            other_csrf = browser_session(other)
            started = post(
                owner,
                "/api/session/start",
                owner_csrf,
                key="start-key-001",
                body={"scenario": "incident-response"},
            )
            assert started.status_code == 202
            lease = started.json()["session"]["lease_id"]
            assert started.json()["session"]["status"] == "PREPARING"
            assert post(
                owner,
                "/api/session/start",
                owner_csrf,
                key="start-key-001",
                body={"scenario": "incident-response"},
            ).json() == started.json()
            assert post(
                other,
                "/api/session/start",
                other_csrf,
                key="start-key-002",
                body={"scenario": "incident-response"},
            ).status_code == 409
            app.state.coordinator.tick()
            current = owner.get("/api/session/current").json()["session"]
            assert current["status"] == "ACTIVE"
            assert current["expires_at"] is not None
            access = post(owner, "/api/session/desktop-access", owner_csrf, body={"lease_id": lease})
            assert access.status_code == 200
            assert access.json()["websocket_url"].startswith("wss://play.test/ws/desktop")
            assert post(other, "/api/session/desktop-access", other_csrf, body={"lease_id": lease}).status_code == 409
            auth_headers = {
                "Origin": ORIGIN,
                "X-Original-URI": f"/ws/desktop?lease_id={lease}",
                "X-Internal-Auth": "internal-secret",
            }
            assert owner.get("/internal/desktop-auth", headers=auth_headers).status_code == 204
            assert other.get("/internal/desktop-auth", headers=auth_headers).status_code == 403
            assert owner.get(
                "/internal/desktop-auth", headers={k: v for k, v in auth_headers.items() if k != "X-Internal-Auth"}
            ).status_code == 403
            ended = post(owner, "/api/session/end", owner_csrf, key="end-key-001", body={"lease_id": lease})
            assert ended.status_code == 202
            assert post(
                owner, "/api/session/end", owner_csrf, key="end-key-001", body={"lease_id": "different-lease-id-1234"}
            ).status_code == 409
            assert owner.get("/internal/desktop-auth", headers=auth_headers).status_code == 403
            assert post(
                other,
                "/api/session/start",
                other_csrf,
                key="start-key-003",
                body={"scenario": "incident-response"},
            ).status_code == 409
            app.state.coordinator.tick()
            assert fake_bridge.drains >= 2
            assert len(fake_agent.reset_ids) == 2
            assert owner.get("/api/session/result").json()["result"]["score"] is None
            next_start = post(
                other,
                "/api/session/start",
                other_csrf,
                key="start-key-004",
                body={"scenario": "incident-response"},
            )
            assert next_start.status_code == 202
            assert next_start.json()["session"]["lease_id"] != lease
            app.state.coordinator.tick()
            assert post(owner, "/api/session/desktop-access", owner_csrf, body={"lease_id": lease}).status_code == 409
            late_end = post(owner, "/api/session/end", owner_csrf, key="end-key-002", body={"lease_id": lease})
            assert late_end.status_code == 200
            assert other.get("/api/session/current").json()["session"]["status"] == "ACTIVE"


def test_origin_csrf_idempotency_and_missing_agent_fail_closed():
    with TemporaryDirectory() as directory:
        app = create_app(settings(Path(directory) / "db.sqlite3", configured=False), background_worker=False)
        with TestClient(app, base_url=ORIGIN) as client:
            assert client.get("/api/availability").json()["available"] is False
            assert client.post("/api/browser-session").status_code == 403
            csrf = browser_session(client)
            assert post(client, "/api/session/start", "wrong", key="start-key-001", body={"scenario": "incident-response"}).status_code == 403
            assert post(client, "/api/session/start", csrf, key="start-key-001", body={"scenario": "incident-response"}).status_code == 503


def test_expired_anonymous_sessions_are_pruned_without_erasing_live_leases_or_results():
    with TemporaryDirectory() as directory:
        clock = Clock()
        app = create_app(
            settings(Path(directory) / "db.sqlite3", configured=False),
            clock=clock, background_worker=False,
        )
        with app.state.db.transaction(write=True) as connection:
            for token_hash, expiry in (("expired", clock.value - 1), ("valid", clock.value + 1000)):
                connection.execute(
                    "INSERT INTO browser_sessions VALUES (?, 'csrf', ?, ?)",
                    (token_hash, clock.value - 100, expiry),
                )
                connection.execute(
                    "INSERT INTO idempotency_keys VALUES (?, 'start', 'key-12345678', 'hash', 202, '{}')",
                    (token_hash,),
                )
            connection.execute(
                """INSERT INTO experiences
                   (session_id, lease_id, browser_hash, scenario, status, created_at, result_json)
                   VALUES ('finished-session', 'finished-lease', 'expired', 'incident-response',
                           'ENDED', ?, '{"status":"pending","score":null}')""",
                (clock.value - 100,),
            )
        with TestClient(app, base_url=ORIGIN):
            with app.state.db.transaction() as connection:
                assert [row[0] for row in connection.execute(
                    "SELECT token_hash FROM browser_sessions ORDER BY token_hash"
                )] == ["valid"]
                assert [row[0] for row in connection.execute(
                    "SELECT browser_hash FROM idempotency_keys"
                )] == ["valid"]
                assert connection.execute(
                    "SELECT result_json FROM experiences WHERE session_id = 'finished-session'"
                ).fetchone() is not None

            with app.state.db.transaction(write=True) as connection:
                connection.execute(
                    "INSERT INTO browser_sessions VALUES ('active', 'csrf', ?, ?)",
                    (clock.value - 100, clock.value - 1),
                )
                connection.execute(
                    "INSERT INTO idempotency_keys VALUES ('active', 'start', 'key-12345678', 'hash', 202, '{}')"
                )
                connection.execute(
                    """INSERT INTO experiences
                       (session_id, lease_id, browser_hash, scenario, status, created_at)
                       VALUES ('active-session', 'active-lease', 'active',
                               'incident-response', 'ACTIVE', ?)""",
                    (clock.value - 100,),
                )
            clock.value += 60
            app.state.coordinator.tick()
            with app.state.db.transaction() as connection:
                assert connection.execute(
                    "SELECT 1 FROM browser_sessions WHERE token_hash = 'active'"
                ).fetchone() is not None
                assert connection.execute(
                    "SELECT 1 FROM idempotency_keys WHERE browser_hash = 'active'"
                ).fetchone() is not None
            with app.state.db.transaction(write=True) as connection:
                connection.execute(
                    "UPDATE experiences SET status = 'ENDED' WHERE session_id = 'active-session'"
                )
            clock.value += 60
            app.state.coordinator.tick()
            with app.state.db.transaction() as connection:
                assert connection.execute(
                    "SELECT 1 FROM browser_sessions WHERE token_hash = 'active'"
                ).fetchone() is None
                assert connection.execute(
                    "SELECT 1 FROM idempotency_keys WHERE browser_hash = 'active'"
                ).fetchone() is None
                assert connection.execute(
                    "SELECT status FROM experiences WHERE session_id = 'active-session'"
                ).fetchone()[0] == "ENDED"


def test_expired_session_pruning_limits_each_write_batch():
    with TemporaryDirectory() as directory:
        clock = Clock()
        app = create_app(
            settings(Path(directory) / "db.sqlite3", configured=False),
            clock=clock, background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN):
            with app.state.db.transaction(write=True) as connection:
                connection.executemany(
                    "INSERT INTO browser_sessions VALUES (?, 'csrf', ?, ?)",
                    ((f"expired-{i}", clock.value - 100, clock.value - 1)
                     for i in range(SESSION_PRUNE_BATCH + 1)),
                )
            clock.value += 60
            app.state.coordinator.tick()
            with app.state.db.transaction() as connection:
                assert connection.execute("SELECT COUNT(*) FROM browser_sessions").fetchone()[0] == 1
            app.state.coordinator.tick()
            with app.state.db.transaction() as connection:
                assert connection.execute("SELECT COUNT(*) FROM browser_sessions").fetchone()[0] == 1
            clock.value += 5
            app.state.coordinator.tick()
            with app.state.db.transaction() as connection:
                assert connection.execute("SELECT COUNT(*) FROM browser_sessions").fetchone()[0] == 0


def test_drain_failure_never_resets_or_reassigns():
    with TemporaryDirectory() as directory:
        fake_agent, fake_bridge = FakeAgent(), FakeBridge(drain_ok=False)
        app = create_app(
            settings(Path(directory) / "db.sqlite3"),
            agent=fake_agent,
            bridge=fake_bridge,
            background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["vm_status"] == "ERROR"
            assert fake_agent.reset_ids == []
            csrf = browser_session(client)
            assert post(client, "/api/session/start", csrf, key="start-key-001", body={"scenario": "incident-response"}).status_code == 503


def test_startup_waits_for_agent_and_retries_the_same_reset_id():
    class DelayedAgent(FakeAgent):
        def __init__(self):
            super().__init__()
            self.unavailable = True

        def reset(self, operation_id):
            self.reset_ids.append(operation_id)
            if self.unavailable:
                raise ConnectionError("host agent is not listening yet")
            return {"operation_id": operation_id, "status": "PENDING", "ready": False}

    with TemporaryDirectory() as directory:
        clock, agent, bridge = Clock(), DelayedAgent(), FakeBridge()
        app = create_app(
            settings(Path(directory) / "db.sqlite3"), agent=agent, bridge=bridge,
            clock=clock, background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            csrf = browser_session(client)
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["vm_status"] == "RESETTING"
            assert post(
                client, "/api/session/start", csrf, key="start-key-001",
                body={"scenario": "incident-response"},
            ).status_code == 503
            app.state.coordinator.tick()
            assert len(agent.reset_ids) == 1  # first backoff is one second
            clock.value += 1
            app.state.coordinator.tick()
            assert len(agent.reset_ids) == 2
            clock.value += 1
            app.state.coordinator.tick()
            assert len(agent.reset_ids) == 2  # second backoff is two seconds

            clock.value += 200  # longer than the usual reset timeout
            agent.unavailable = False
            app.state.coordinator.tick()
            assert len(agent.reset_ids) == 3
            assert len(set(agent.reset_ids)) == 1
            with app.state.db.transaction() as connection:
                rows = connection.execute("SELECT operation_id, status, updated_at FROM reset_operations").fetchall()
            assert len(rows) == 1
            assert rows[0]["status"] == "RUNNING"
            assert rows[0]["updated_at"] == clock.value
            clock.value += 1
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["available"] is True


def test_started_reset_failure_does_not_auto_retry():
    with TemporaryDirectory() as directory:
        clock, agent, bridge = Clock(), FakeAgent(), FakeBridge()
        agent.fail_reset = True
        app = create_app(
            settings(Path(directory) / "db.sqlite3"), agent=agent, bridge=bridge,
            clock=clock, background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["vm_status"] == "ERROR"
            clock.value += 1000
            for _ in range(3):
                app.state.coordinator.tick()
            assert len(agent.reset_ids) == 1
            assert client.get("/api/availability").json()["available"] is False


def test_reset_failure_ends_participant_session_but_keeps_vm_unavailable():
    with TemporaryDirectory() as directory:
        agent, bridge = FakeAgent(), FakeBridge()
        app = create_app(
            settings(Path(directory) / "db.sqlite3"),
            agent=agent, bridge=bridge, background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            app.state.coordinator.tick()
            csrf = browser_session(client)
            started = post(
                client, "/api/session/start", csrf, key="start-key-001",
                body={"scenario": "incident-response"},
            )
            lease_id = started.json()["session"]["lease_id"]
            app.state.coordinator.tick()
            ended = post(
                client, "/api/session/end", csrf, key="end-key-001",
                body={"lease_id": lease_id},
            )
            assert ended.status_code == 202
            agent.fail_reset = True
            app.state.coordinator.tick()
            assert client.get("/api/session/current").json()["session"] is None
            assert client.get("/api/session/result").json()["result"]["status"] == "reset_failed"
            availability = client.get("/api/availability").json()
            assert availability["vm_status"] == "ERROR" and availability["available"] is False


def test_ready_slot_stops_accepting_starts_when_host_health_fails():
    with TemporaryDirectory() as directory:
        agent, bridge = FakeAgent(), FakeBridge()
        app = create_app(
            settings(Path(directory) / "db.sqlite3"),
            agent=agent, bridge=bridge, background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["available"] is True
            csrf = browser_session(client)
            agent.ready = False
            assert post(
                client, "/api/session/start", csrf, key="start-key-001",
                body={"scenario": "incident-response"},
            ).status_code == 503
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["available"] is False
            assert client.get("/api/availability").json()["vm_status"] == "READY"
            agent.ready = True
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["available"] is True
            agent.ready = False
            for _ in range(3):
                app.state.coordinator.tick()
            assert client.get("/api/availability").json()["vm_status"] == "ERROR"


def test_two_browsers_cannot_claim_single_vm_concurrently():
    with TemporaryDirectory() as directory:
        app = create_app(
            settings(Path(directory) / "db.sqlite3"),
            agent=FakeAgent(),
            bridge=FakeBridge(),
            background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as first:
            second = TestClient(app, base_url=ORIGIN)
            app.state.coordinator.tick()
            tokens = [browser_session(first), browser_session(second)]

            def claim(args):
                client, csrf, key = args
                return post(client, "/api/session/start", csrf, key=key, body={"scenario": "incident-response"}).status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = list(pool.map(claim, [(first, tokens[0], "start-key-001"), (second, tokens[1], "start-key-002")]))
            assert sorted(codes) == [202, 409]


def test_server_time_expiration_and_restart_invalidate_old_lease():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "db.sqlite3"
        clock = Clock()
        first_agent, first_bridge = FakeAgent(), FakeBridge()
        app = create_app(
            settings(path), agent=first_agent, bridge=first_bridge,
            clock=clock, background_worker=False,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            app.state.coordinator.tick()
            csrf = browser_session(client)
            started = post(
                client, "/api/session/start", csrf, key="start-key-001",
                body={"scenario": "incident-response"},
            )
            lease = started.json()["session"]["lease_id"]
            app.state.coordinator.tick()
            clock.value += 31
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["vm_status"] == "RESETTING"
            assert post(client, "/api/session/desktop-access", csrf, body={"lease_id": lease}).status_code == 409
            app.state.coordinator.tick()
            assert client.get("/api/availability").json()["available"] is True
        restarted = create_app(
            settings(path), agent=FakeAgent(), bridge=FakeBridge(),
            clock=clock, background_worker=False,
        )
        with TestClient(restarted, base_url=ORIGIN) as client:
            assert client.get("/api/availability").json()["available"] is False
            restarted.state.coordinator.tick()
            assert client.get("/api/availability").json()["available"] is True
            assert client.get("/api/session/current").status_code == 401
            with restarted.state.db.transaction() as connection:
                row = connection.execute("SELECT status FROM experiences WHERE lease_id = ?", (lease,)).fetchone()
            assert row["status"] == "ENDED"


def test_real_websockify_child_closes_listener_on_drain():
    executable = Path(sys.executable).parent / ("websockify.exe" if sys.platform == "win32" else "websockify")
    if not executable.exists():
        pytest.skip("websockify executable is not installed")
    with RfbStub() as stub, TemporaryDirectory() as directory:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        config = settings(Path(directory) / "db.sqlite3")
        config = Settings(**{
            **config.__dict__,
            "websockify_bin": str(executable),
            "websockify_port": port,
            "vnc_host": "127.0.0.1",
            "vnc_port": stub.port,
        })
        bridge = WebsockifyBridge(config)
        try:
            assert bridge.open() is True
            assert bridge.healthy() is True
        finally:
            assert bridge.drain() is True
        assert bridge.healthy() is False


def test_bridge_health_rechecks_the_vnc_banner_even_when_proxy_is_listening(monkeypatch):
    with RfbStub() as stub, TemporaryDirectory() as directory:
        config = settings(Path(directory) / "db.sqlite3")
        config = Settings(**{
            **config.__dict__,
            "vnc_host": "127.0.0.1",
            "vnc_port": stub.port,
        })
        bridge = WebsockifyBridge(config)
        bridge.process = type("RunningProcess", (), {"poll": lambda self: None})()
        monkeypatch.setattr(bridge, "_listening", lambda: True)

        assert bridge.healthy() is True
        stub.banner = b"HTTP/1.1 200\n"
        assert bridge.healthy() is False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux child wrapper")
def test_websockify_child_accepts_path_executable(monkeypatch):
    executable = Path(sys.executable).parent / "websockify"
    if not executable.exists():
        pytest.skip("websockify executable is not installed")
    with RfbStub() as stub, TemporaryDirectory() as directory:
        command_name = "oneclick-test-websockify"
        (Path(directory) / command_name).symlink_to(executable)
        monkeypatch.setenv("PATH", directory + os.pathsep + os.environ.get("PATH", ""))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            websocket_port = probe.getsockname()[1]
        config = settings(Path(directory) / "db.sqlite3")
        config = Settings(**{
            **config.__dict__,
            "websockify_bin": command_name,
            "websockify_port": websocket_port,
            "vnc_host": "127.0.0.1",
            "vnc_port": stub.port,
        })
        bridge = WebsockifyBridge(config)
        try:
            assert bridge.open() is True
            assert bridge.healthy() is True
        finally:
            assert bridge.drain() is True


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux parent-death signal")
def test_websockify_exits_when_api_parent_dies_abruptly():
    executable = Path(sys.executable).parent / "websockify"
    if not executable.exists():
        pytest.skip("websockify executable is not installed")
    with RfbStub() as stub, TemporaryDirectory() as directory:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            websocket_port = probe.getsockname()[1]
        launch = """
import os
import sys
from pathlib import Path
from backend.main import Settings, WebsockifyBridge

bridge = WebsockifyBridge(Settings(
    public_origin='https://play.test', database_path=Path(sys.argv[1]),
    websockify_bin=sys.argv[2], websockify_port=int(sys.argv[3]),
    vnc_host='127.0.0.1', vnc_port=int(sys.argv[4]),
))
if not bridge.open():
    os._exit(3)
print(bridge.process.pid, flush=True)
os._exit(0)
"""
        child_pid = None
        try:
            result = subprocess.run(
                [sys.executable, "-c", launch, str(Path(directory) / "unused.sqlite3"),
                 str(executable), str(websocket_port), str(stub.port)],
                cwd=Path(__file__).resolve().parents[2], capture_output=True,
                text=True, timeout=12, check=False,
            )
            assert result.returncode == 0
            child_pid = int(result.stdout.strip())
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", websocket_port), timeout=0.2):
                        pass
                except OSError:
                    break
                time.sleep(0.1)
            else:
                pytest.fail("websockify listener survived its API parent")
        finally:
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass


@pytest.mark.skipif(os.name != "posix", reason="Process-group drain is deployed on Ubuntu")
def test_drain_closes_an_existing_websocket_connection():
    executable = Path(sys.executable).parent / "websockify"
    if not executable.exists():
        pytest.skip("websockify executable is not installed")
    with RfbStub() as stub:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            websocket_port = probe.getsockname()[1]
        with TemporaryDirectory() as directory:
            config = settings(Path(directory) / "db.sqlite3")
            config = Settings(**{
                **config.__dict__,
                "websockify_bin": str(executable),
                "websockify_port": websocket_port,
                "vnc_host": "127.0.0.1",
                "vnc_port": stub.port,
            })
            bridge = WebsockifyBridge(config)
            assert bridge.open() is True
            try:
                with socket.create_connection(("127.0.0.1", websocket_port), timeout=3) as websocket:
                    websocket.settimeout(3)
                    websocket.sendall(
                        b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                        b"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
                    )
                    assert b"101" in websocket.recv(4096)
                    assert bridge.drain() is True
                    for _ in range(8):
                        try:
                            remaining = websocket.recv(4096)
                        except (ConnectionResetError, BrokenPipeError):
                            remaining = b""
                        if remaining == b"":
                            break
                    else:
                        pytest.fail("Old WebSocket stayed open after bridge drain")
            finally:
                bridge.drain()


def test_bridge_rejects_a_non_vnc_target():
    executable = Path(sys.executable).parent / ("websockify.exe" if sys.platform == "win32" else "websockify")
    if not executable.exists():
        pytest.skip("websockify executable is not installed")
    with RfbStub(b"HTTP/1.1 200\n") as wrong_service, TemporaryDirectory() as directory:
        config = settings(Path(directory) / "db.sqlite3")
        config = Settings(**{
            **config.__dict__,
            "websockify_bin": str(executable),
            "vnc_host": "127.0.0.1",
            "vnc_port": wrong_service.port,
        })
        bridge = WebsockifyBridge(config)
        assert bridge.open() is False
