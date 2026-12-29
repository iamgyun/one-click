import socket
import threading
from contextlib import contextmanager
from time import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect
from test_lifecycle_api import ORIGIN, FakeAgent, begin, bootstrap, end, vm_state, wait_for
from test_lifecycle_api import lifecycle_settings as lifecycle_settings

from app.application import create_app
from app.models import Experience
from app.session_service import write_session

BANNER = b"RFB 003.008\n"


class VncPeer:
    """Binary loopback peer only; no remote screen or keyboard is used."""

    def __init__(self):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.listener.listen(4)
        self.listener.settimeout(0.1)
        self.stop = threading.Event()
        self.closed = threading.Event()
        self.closed.set()
        self.lock = threading.Lock()
        self.sockets = set()
        self.workers = []
        self.thread = threading.Thread(target=self._accept)
        self.thread.start()

    def _accept(self):
        while not self.stop.is_set():
            try:
                client, _ = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with self.lock:
                self.sockets.add(client)
                self.closed.clear()
            worker = threading.Thread(target=self._echo, args=(client,))
            self.workers.append(worker)
            worker.start()

    def _echo(self, client):
        try:
            client.settimeout(0.1)
            client.sendall(BANNER)
            while not self.stop.is_set():
                try:
                    payload = client.recv(65536)
                except TimeoutError:
                    continue
                if not payload:
                    return
                client.sendall(payload)
        except OSError:
            pass
        finally:
            client.close()
            with self.lock:
                self.sockets.discard(client)
                if not self.sockets:
                    self.closed.set()

    def close(self):
        self.stop.set()
        self.listener.close()
        with self.lock:
            clients = list(self.sockets)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()
        self.thread.join(timeout=2)
        for worker in self.workers:
            worker.join(timeout=2)
        assert not self.thread.is_alive()
        assert not any(worker.is_alive() for worker in self.workers)

    def disconnect_clients(self):
        with self.lock:
            clients = list(self.sockets)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


@contextmanager
def peer():
    instance = VncPeer()
    try:
        yield instance
    finally:
        instance.close()


def connect(client, headers, lease_id, **extra):
    return client.websocket_connect(
        f"/ws/desktop?lease_id={lease_id}",
        headers={"Origin": ORIGIN, "Cookie": headers["Cookie"], **extra},
    )


def test_binary_bridge_and_end_drain_before_host_reset(lifecycle_settings):
    with peer() as upstream:
        settings = lifecycle_settings.model_copy(update={"vnc_port": upstream.port})
        checks = []

        def record_drained(_operation_id):
            checks.append(upstream.closed.wait(timeout=1))

        agent = FakeAgent(on_reset=record_drained)
        app = create_app(settings, agent_client=agent)
        with TestClient(app, base_url=ORIGIN) as client:
            wait_for(lambda: vm_state(client) == "READY")
            headers = bootstrap(client)
            active = begin(client, headers)
            with connect(client, headers, active["lease_id"]) as websocket:
                assert websocket.receive_bytes() == BANNER
                websocket.send_bytes(b"synthetic-binary-payload")
                assert websocket.receive_bytes() == b"synthetic-binary-payload"
                assert not upstream.closed.is_set()
                response = end(client, headers, active["lease_id"])
                assert response.status_code == 202, response.text
                with pytest.raises(WebSocketDisconnect) as disconnected:
                    websocket.receive_bytes()
                assert disconnected.value.code == 1000
                assert disconnected.value.reason == ""
                wait_for(lambda: vm_state(client) == "READY")
                assert upstream.closed.wait(timeout=1)
                assert len(checks) >= 2 and all(checks)


def test_reconnect_replaces_prior_screen_without_extending_lease(lifecycle_settings):
    with peer() as upstream:
        settings = lifecycle_settings.model_copy(update={"vnc_port": upstream.port})
        app = create_app(settings, agent_client=FakeAgent())
        with TestClient(app, base_url=ORIGIN) as client:
            wait_for(lambda: vm_state(client) == "READY")
            headers = bootstrap(client)
            active = begin(client, headers)
            with connect(client, headers, active["lease_id"]) as previous:
                assert previous.receive_bytes() == BANNER
                with connect(client, headers, active["lease_id"]) as replacement:
                    assert replacement.receive_bytes() == BANNER
                    with pytest.raises(WebSocketDisconnect) as replaced:
                        previous.receive_bytes()
                    assert replaced.value.code == 4001
                    assert replaced.value.reason == "DESKTOP_REPLACED"
                    replacement.send_bytes(b"resumed")
                    assert replacement.receive_bytes() == b"resumed"
                    current = client.get("/api/session/current", headers=headers).json()["session"]
                    assert current["expires_at"] == active["expires_at"]
                    with Session(app.state.engine) as db:
                        assert db.get(Experience, active["session_id"]).disconnect_deadline is None

                    # A deliberate connection from the old tab may take control back.
                    with connect(client, headers, active["lease_id"]) as manual_return:
                        assert manual_return.receive_bytes() == BANNER
                        with pytest.raises(WebSocketDisconnect) as replaced_again:
                            replacement.receive_bytes()
                        assert replaced_again.value.code == 4001
                        assert replaced_again.value.reason == "DESKTOP_REPLACED"
                        manual_return.send_bytes(b"manual-return")
                        assert manual_return.receive_bytes() == b"manual-return"
                        current = client.get("/api/session/current", headers=headers).json()[
                            "session"
                        ]
                        assert current["lease_id"] == active["lease_id"]
                        assert current["expires_at"] == active["expires_at"]
                        assert vm_state(client) == "ACTIVE"


def test_websocket_expiry_closes_existing_socket(lifecycle_settings):
    with peer() as upstream:
        settings = lifecycle_settings.model_copy(update={"vnc_port": upstream.port})
        app = create_app(settings, agent_client=FakeAgent())
        with TestClient(app, base_url=ORIGIN) as client:
            wait_for(lambda: vm_state(client) == "READY")
            headers = bootstrap(client)
            active = begin(client, headers)
            with connect(client, headers, active["lease_id"]) as websocket:
                assert websocket.receive_bytes() == BANNER
                with write_session(app.state.engine) as db:
                    db.get(Experience, active["session_id"]).expires_at = int(time()) - 1
                with pytest.raises(WebSocketDisconnect) as disconnected:
                    websocket.receive_bytes()
                assert disconnected.value.code == 1000
                assert disconnected.value.reason == ""
            wait_for(lambda: vm_state(client) == "READY")
            assert upstream.closed.wait(timeout=1)


@pytest.mark.parametrize("cause", ["upstream_eof", "text_frame"])
def test_transport_end_closes_both_sides_and_starts_reconnect_grace(lifecycle_settings, cause):
    with peer() as upstream:
        settings = lifecycle_settings.model_copy(update={"vnc_port": upstream.port})
        app = create_app(settings, agent_client=FakeAgent())
        with TestClient(app, base_url=ORIGIN) as client:
            wait_for(lambda: vm_state(client) == "READY")
            headers = bootstrap(client)
            active = begin(client, headers)
            with connect(client, headers, active["lease_id"]) as websocket:
                assert websocket.receive_bytes() == BANNER
                if cause == "upstream_eof":
                    upstream.disconnect_clients()
                else:
                    websocket.send_text("not-a-binary-vnc-frame")
                with pytest.raises(WebSocketDisconnect) as disconnected:
                    websocket.receive_bytes()
                assert disconnected.value.code == 1000
                assert disconnected.value.reason == ""
            assert upstream.closed.wait(timeout=1)

            def deadline():
                with Session(app.state.engine) as db:
                    row = db.get(Experience, active["session_id"])
                    return row.disconnect_deadline

            value = wait_for(deadline)
            assert int(time()) < value <= int(time()) + settings.reconnect_grace_seconds
            assert vm_state(client) == "ACTIVE"
            if cause == "upstream_eof":
                # A transient transport loss is reconnectable with the same lease.
                with connect(client, headers, active["lease_id"]) as resumed:
                    assert resumed.receive_bytes() == BANNER
                    resumed.send_bytes(b"network-recovery")
                    assert resumed.receive_bytes() == b"network-recovery"
                    current = client.get("/api/session/current", headers=headers).json()["session"]
                    assert current["expires_at"] == active["expires_at"]
            # Expiring the grace period must reset; the web UI need not be open.
            with write_session(app.state.engine) as db:
                db.get(Experience, active["session_id"]).disconnect_deadline = int(time()) - 1
            wait_for(lambda: vm_state(client) == "READY")
            with Session(app.state.engine) as db:
                assert db.get(Experience, active["session_id"]).status == "EXPIRED"


@pytest.mark.parametrize("kind", ["origin", "cookie", "lease", "duplicate_query"])
def test_websocket_denial_does_not_open_tcp_connection(lifecycle_settings, kind):
    with peer() as upstream:
        settings = lifecycle_settings.model_copy(update={"vnc_port": upstream.port})
        app = create_app(settings, agent_client=FakeAgent())
        with TestClient(app, base_url=ORIGIN) as client:
            wait_for(lambda: vm_state(client) == "READY")
            headers = bootstrap(client)
            active = begin(client, headers)
            address = f"/ws/desktop?lease_id={active['lease_id']}"
            ws_headers = {"Origin": ORIGIN, "Cookie": headers["Cookie"]}
            if kind == "origin":
                ws_headers["Origin"] = "https://invalid.example"
            elif kind == "cookie":
                ws_headers["Cookie"] = "oneclick_session=invalid"
            elif kind == "lease":
                address = "/ws/desktop?lease_id=00000000-0000-4000-8000-000000000000"
            else:
                address += "&lease_id=" + active["lease_id"]
            with (
                pytest.raises(WebSocketDisconnect),
                client.websocket_connect(address, headers=ws_headers),
            ):
                pass
            assert upstream.closed.is_set()
