"""Fixed Windows loopback relay for WSL to reach this VM's VMware VNC port.

No address or port can be supplied by a caller. VNC traffic is never logged.
The relay accepts a bounded number of simultaneous clients so a readiness
probe does not block a noVNC connection. Both sockets close on EOF.
"""

from __future__ import annotations

import select
import socket
import sys
import threading
import time


LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 5905
UPSTREAM_HOST = "127.0.0.1"
UPSTREAM_PORT = 5903
CHUNK_SIZE = 64 * 1024
MAX_CLIENTS = 8
CONNECT_TIMEOUT_SECONDS = 3
IO_TIMEOUT_SECONDS = 10
# Closing a socket normally interrupts sendall, but allow its full timeout too.
SHUTDOWN_TIMEOUT_SECONDS = max(CONNECT_TIMEOUT_SECONDS, IO_TIMEOUT_SECONDS) + 2


def forward(client: socket.socket, upstream: socket.socket) -> None:
    """Copy bytes in both directions without inspecting or recording them."""
    client.settimeout(IO_TIMEOUT_SECONDS)
    upstream.settimeout(IO_TIMEOUT_SECONDS)
    peers = {client: upstream, upstream: client}
    while True:
        try:
            readable, _, _ = select.select((client, upstream), (), (), 0.5)
        except (OSError, ValueError):
            return
        for source in readable:
            try:
                data = source.recv(CHUNK_SIZE)
                if not data:
                    return
                peers[source].sendall(data)
            except (OSError, socket.timeout):
                return


def serve(
    stop: threading.Event | None = None,
    ready: threading.Event | None = None,
    *,
    announce: bool = False,
) -> None:
    """Listen only on Windows loopback and connect only to VMware loopback."""
    stop = stop or threading.Event()
    slots = threading.BoundedSemaphore(MAX_CLIENTS)
    active: set[socket.socket] = set()
    workers: set[threading.Thread] = set()
    lock = threading.Lock()

    def handle(client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            with client:
                try:
                    with socket.create_connection(
                        (UPSTREAM_HOST, UPSTREAM_PORT), timeout=CONNECT_TIMEOUT_SECONDS
                    ) as upstream:
                        with lock:
                            active.add(upstream)
                        if stop.is_set():
                            return
                        forward(client, upstream)
                except OSError:
                    # The backend RFB-banner probe will report an unavailable VM.
                    pass
        finally:
            with lock:
                active.discard(client)
                if upstream is not None:
                    active.discard(upstream)
                workers.discard(threading.current_thread())
            slots.release()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            listener.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        listener.bind((LISTEN_HOST, LISTEN_PORT))
        listener.listen(MAX_CLIENTS)
        listener.settimeout(0.25)
        if announce:
            print("COSMOHACK VNC loopback relay listening on 127.0.0.1:5905", flush=True)
        if ready is not None:
            ready.set()
        try:
            while not stop.is_set():
                try:
                    client, _ = listener.accept()
                except socket.timeout:
                    continue
                if stop.is_set():
                    client.close()
                    break
                if not slots.acquire(blocking=False):
                    client.close()
                    continue
                with lock:
                    active.add(client)
                worker = threading.Thread(
                    target=handle, args=(client,), name="vnc-loopback-relay-client", daemon=True
                )
                with lock:
                    workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    with lock:
                        active.discard(client)
                        workers.discard(worker)
                    slots.release()
                    client.close()
                    raise
        finally:
            stop.set()
            with lock:
                sockets = list(active)
                remaining_workers = list(workers)
            for peer in sockets:
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                peer.close()
            deadline = time.monotonic() + SHUTDOWN_TIMEOUT_SECONDS
            for worker in remaining_workers:
                worker.join(max(0, deadline - time.monotonic()))
            if any(worker.is_alive() for worker in remaining_workers):
                raise RuntimeError("VNC relay workers did not stop before shutdown timeout")


def main() -> None:
    if len(sys.argv) != 1:
        raise SystemExit("This fixed loopback relay takes no arguments")
    try:
        serve(announce=True)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
