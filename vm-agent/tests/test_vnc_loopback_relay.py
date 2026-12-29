"""Exercise the fixed relay without touching the real VMware VNC port."""

from __future__ import annotations

import importlib.util
import socket
import threading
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


if __name__ == "__main__":
    unittest.main()
