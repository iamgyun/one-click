"""Exercise the fixed relay without touching the real VMware VNC port."""

from __future__ import annotations

import importlib.util
import socket
import threading
import time
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "vnc_loopback_relay.py"
spec = importlib.util.spec_from_file_location("vnc_loopback_relay", SCRIPT)
assert spec and spec.loader
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


def free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class VncLoopbackRelayTests(unittest.TestCase):
    def test_production_addresses_are_fixed_to_loopback(self) -> None:
        self.assertEqual((relay.LISTEN_HOST, relay.LISTEN_PORT), ("127.0.0.1", 5905))
        self.assertEqual((relay.UPSTREAM_HOST, relay.UPSTREAM_PORT), ("127.0.0.1", 5903))

    def test_relay_passes_banners_while_another_client_is_connected(self) -> None:
        banner = b"RFB 003.008\n"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as fake_vnc:
            fake_vnc.bind(("127.0.0.1", 0))
            fake_vnc.listen(1)
            fake_vnc.settimeout(3)
            upstream_port = fake_vnc.getsockname()[1]
            relay_port = free_loopback_port()
            stop = threading.Event()
            ready = threading.Event()
            failures: list[BaseException] = []

            def run() -> None:
                try:
                    relay.serve(stop, ready)
                except BaseException as exc:
                    failures.append(exc)

            with mock.patch.object(relay, "LISTEN_PORT", relay_port), mock.patch.object(
                relay, "UPSTREAM_PORT", upstream_port
            ):
                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                try:
                    self.assertTrue(ready.wait(3), "relay did not bind")
                    with socket.create_connection(("127.0.0.1", relay_port), timeout=3) as first:
                        first.settimeout(3)
                        first_upstream, _ = fake_vnc.accept()
                        with first_upstream:
                            first_upstream.settimeout(3)
                            first_upstream.sendall(banner)
                            self.assertEqual(first.recv(len(banner)), banner)
                            with socket.create_connection(("127.0.0.1", relay_port), timeout=3) as second:
                                second.settimeout(3)
                                second_upstream, _ = fake_vnc.accept()
                                with second_upstream:
                                    second_upstream.settimeout(3)
                                    second_upstream.sendall(banner)
                                    self.assertEqual(second.recv(len(banner)), banner)
                                    second.sendall(banner)
                                    self.assertEqual(second_upstream.recv(len(banner)), banner)
                            first.sendall(banner)
                            self.assertEqual(first_upstream.recv(len(banner)), banner)
                finally:
                    stop.set()
                    worker.join(3)
                self.assertFalse(worker.is_alive(), "relay did not stop")
                self.assertEqual(failures, [])

    def test_shutdown_waits_for_pending_connect_and_closes_upstream(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as fake_vnc:
            fake_vnc.bind(("127.0.0.1", 0))
            fake_vnc.listen(1)
            fake_vnc.settimeout(5)
            relay_port = free_loopback_port()
            stop = threading.Event()
            ready = threading.Event()
            connect_started = threading.Event()
            failures: list[BaseException] = []
            original_connect = socket.create_connection

            def delayed_connect(*args: object, **kwargs: object) -> socket.socket:
                connect_started.set()
                time.sleep(2.7)
                return original_connect(*args, **kwargs)

            def run() -> None:
                try:
                    relay.serve(stop, ready)
                except BaseException as exc:
                    failures.append(exc)

            with mock.patch.object(relay, "LISTEN_PORT", relay_port), mock.patch.object(
                relay, "UPSTREAM_PORT", fake_vnc.getsockname()[1]
            ), mock.patch.object(relay.socket, "create_connection", side_effect=delayed_connect):
                server = threading.Thread(target=run, daemon=True)
                server.start()
                try:
                    self.assertTrue(ready.wait(3), "relay did not bind")
                    with original_connect(("127.0.0.1", relay_port), timeout=3):
                        self.assertTrue(connect_started.wait(3), "upstream connect did not start")
                        stop.set()
                        server.join(2.25)
                        self.assertTrue(server.is_alive(), "relay returned with connect still pending")
                        upstream, _ = fake_vnc.accept()
                        with upstream:
                            upstream.settimeout(3)
                            server.join(5)
                            self.assertFalse(server.is_alive(), "relay did not drain its worker")
                            self.assertEqual(upstream.recv(1), b"", "upstream remained open")
                    self.assertEqual(failures, [])
                    self.assertFalse(
                        any(thread.name == "vnc-loopback-relay-client" for thread in threading.enumerate()),
                        "relay left a client worker running",
                    )
                finally:
                    stop.set()
                    server.join(6)

    def test_shutdown_closes_both_ends_of_active_forwarding(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as fake_vnc:
            fake_vnc.bind(("127.0.0.1", 0))
            fake_vnc.listen(1)
            fake_vnc.settimeout(3)
            relay_port = free_loopback_port()
            stop = threading.Event()
            ready = threading.Event()
            failures: list[BaseException] = []

            def run() -> None:
                try:
                    relay.serve(stop, ready)
                except BaseException as exc:
                    failures.append(exc)

            with mock.patch.object(relay, "LISTEN_PORT", relay_port), mock.patch.object(
                relay, "UPSTREAM_PORT", fake_vnc.getsockname()[1]
            ):
                server = threading.Thread(target=run, daemon=True)
                server.start()
                try:
                    self.assertTrue(ready.wait(3), "relay did not bind")
                    with socket.create_connection(("127.0.0.1", relay_port), timeout=3) as client:
                        upstream, _ = fake_vnc.accept()
                        with upstream:
                            client.settimeout(3)
                            upstream.settimeout(3)
                            stop.set()
                            server.join(3)
                            self.assertFalse(server.is_alive(), "relay did not stop active forwarding")
                            self.assertEqual(client.recv(1), b"")
                            self.assertEqual(upstream.recv(1), b"")
                    self.assertEqual(failures, [])
                finally:
                    stop.set()
                    server.join(6)


if __name__ == "__main__":
    unittest.main()
