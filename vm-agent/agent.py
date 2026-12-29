"""Private, fixed-target VMware Workstation host agent.

The caller can request a reset operation, but cannot supply a VM path, snapshot,
command, or readiness target. Those values come only from the host environment.
"""

from __future__ import annotations

import base64
import hmac
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
OPERATION_ID = re.compile(r"[A-Za-z0-9_-]{8,128}\Z")
PRIVATE_RANGES = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
    )
)
TAILNET_RANGE = ipaddress.ip_network("100.64.0.0/10")
REQUEST_TIMEOUT_SECONDS = 5
SHUTDOWN_GRACE_SECONDS = 15
TERMINAL_WRITE_ATTEMPTS = 3


def remaining(deadline: float | None, maximum: float) -> float:
    if deadline is None:
        return maximum
    return min(maximum, max(0.0, deadline - time.monotonic()))


def private_ipv4(value: str, *, allow_tailnet: bool = False) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return address.version == 4 and (
        any(address in network for network in PRIVATE_RANGES)
        or (allow_tailnet and address in TAILNET_RANGE)
    )


class AgentError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class StepError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Config:
    vmrun_path: Path
    vmx_path: Path
    snapshot_name: str
    token: str = field(repr=False)
    bind: str
    port: int
    db_path: Path
    vnc_port: int
    ready_url: str
    command_timeout: float = 60.0
    ready_timeout: float = 120.0
    poll_interval: float = 2.0
    encryption_password: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> Config:
        def required(name: str) -> str:
            value = os.environ.get(name, "").strip()
            if not value:
                raise ValueError(f"{name} must be set")
            return value

        token = os.environ.get("HOST_AGENT_TOKEN", "")
        if len(token) < 32 or re.fullmatch(r"[\x21-\x7e]+", token) is None:
            raise ValueError(
                "HOST_AGENT_TOKEN must contain at least 32 visible ASCII characters without spaces"
            )
        bind = os.environ.get("HOST_AGENT_BIND", "127.0.0.1").strip()
        if not private_ipv4(bind, allow_tailnet=True):
            raise ValueError(
                "HOST_AGENT_BIND must be a private, Tailnet, or loopback IPv4 address"
            )

        vmrun_path = Path(required("VMRUN_PATH"))
        vmx_path = Path(required("VMX_PATH"))
        if not vmrun_path.is_absolute() or not vmrun_path.is_file():
            raise ValueError("VMRUN_PATH must name an existing absolute file")
        if (
            not vmx_path.is_absolute()
            or not vmx_path.is_file()
            or vmx_path.suffix.lower() != ".vmx"
        ):
            raise ValueError("VMX_PATH must name an existing absolute .vmx file")
        snapshot = os.environ.get("VM_SNAPSHOT_NAME", "clean")
        if snapshot != "clean":
            raise ValueError("VM_SNAPSHOT_NAME must be exactly clean")

        ready_url = required("VM_READY_URL")
        parsed = urlsplit(ready_url)
        if (
            parsed.scheme != "http"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not private_ipv4(parsed.hostname)
        ):
            raise ValueError(
                "VM_READY_URL must use a fixed private or loopback IPv4 HTTP address"
            )
        try:
            ready_port = parsed.port
        except ValueError as exc:
            raise ValueError("VM_READY_URL port is invalid") from exc
        if ready_port is not None and not 1 <= ready_port <= 65535:
            raise ValueError("VM_READY_URL port is invalid")

        db_setting = os.environ.get("HOST_AGENT_DB_PATH", "var/host-agent.sqlite3")
        if not db_setting.strip():
            raise ValueError("HOST_AGENT_DB_PATH must name a database file")
        windows_db_path = PureWindowsPath(db_setting)
        db_path = Path(db_setting)
        if not db_path.is_absolute() and windows_db_path.anchor:
            raise ValueError(
                "HOST_AGENT_DB_PATH must be a plain relative or fully absolute path"
            )
        db_path = (
            (ROOT / db_path).resolve()
            if not db_path.is_absolute()
            else db_path.resolve()
        )
        config = cls(
            vmrun_path=vmrun_path,
            vmx_path=vmx_path,
            snapshot_name=snapshot,
            token=token,
            bind=bind,
            port=int(os.environ.get("HOST_AGENT_PORT", "9000")),
            db_path=db_path,
            vnc_port=int(os.environ.get("VNC_PORT", "5903")),
            ready_url=ready_url,
            command_timeout=float(os.environ.get("VMRUN_TIMEOUT_SECONDS", "60")),
            ready_timeout=float(os.environ.get("VM_READY_TIMEOUT_SECONDS", "120")),
            poll_interval=float(os.environ.get("VM_READY_POLL_SECONDS", "2")),
            encryption_password=os.environ.get("VM_ENCRYPTION_PASSWORD") or None,
        )
        if not 1 <= config.port <= 65535 or not 1 <= config.vnc_port <= 65535:
            raise ValueError("HOST_AGENT_PORT and VNC_PORT must be valid ports")
        if not all(
            math.isfinite(value) and value > 0
            for value in (
                config.command_timeout,
                config.ready_timeout,
                config.poll_interval,
            )
        ):
            raise ValueError("agent timeouts must be finite and positive")
        return config


class Vmrun:
    def __init__(self, config: Config):
        self.config = config

    def _call(self, *arguments: str, timeout: float | None = None) -> str:
        command = [str(self.config.vmrun_path), "-T", "ws"]
        if self.config.encryption_password:
            command.extend(["-vp", self.config.encryption_password])
        command.extend(arguments)
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=min(self.config.command_timeout, timeout)
                if timeout is not None
                else self.config.command_timeout,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise StepError("VMRUN_TIMEOUT") from exc
        except OSError as exc:
            raise StepError("VMRUN_UNAVAILABLE") from exc
        if result.returncode != 0:
            # vmrun output may contain local paths or credentials, so it is not
            # returned to browsers or recorded in the operation journal.
            raise StepError("VMRUN_FAILED")
        return result.stdout

    def is_running(self, *, timeout: float | None = None) -> bool:
        target = os.path.normcase(os.path.normpath(str(self.config.vmx_path)))
        for line in self._call("list", timeout=timeout).splitlines():
            if os.path.normcase(os.path.normpath(line.strip().strip('"'))) == target:
                return True
        return False

    def has_fixed_snapshot(self) -> bool:
        # listSnapshots opens the encrypted fixed VM without changing its state.
        # Match a complete line so a similarly named snapshot cannot pass.
        names = self._call("listSnapshots", str(self.config.vmx_path)).splitlines()
        return sum(line.strip() == self.config.snapshot_name for line in names) == 1

    def stop(self) -> None:
        self._call("stop", str(self.config.vmx_path), "hard")

    def revert(self) -> None:
        self._call(
            "revertToSnapshot", str(self.config.vmx_path), self.config.snapshot_name
        )

    def start(self) -> None:
        self._call("start", str(self.config.vmx_path), "nogui")


class Readiness:
    def __init__(
        self, config: Config, vmrun: Vmrun, vnc_probe: VncClientDrain | None = None
    ):
        self.config = config
        self.vmrun = vmrun
        self.vnc_probe = vnc_probe or VncClientDrain(config.vnc_port, config.vmx_path)

    def observe(self, *, deadline: float | None = None) -> dict:
        if remaining(deadline, self.config.command_timeout) <= 0:
            return self._not_ready()
        try:
            running = self.vmrun.is_running(
                timeout=remaining(deadline, self.config.command_timeout)
            )
        except StepError as exc:
            result = self._not_ready()
            # The health response is unchanged; only reset polling needs the
            # concrete vmrun failure instead of a generic readiness timeout.
            if deadline is not None:
                result["error"] = exc.code
            return result
        vnc = running and remaining(deadline, 1) > 0 and self._vnc_ready(deadline)
        app = vnc and remaining(deadline, 1) > 0 and self._app_ready(deadline)
        return {
            "ok": True,
            "vm_running": running,
            "vnc_ready": bool(vnc),
            "app_ready": bool(app),
            "vm_ready": bool(running and vnc and app),
        }

    @staticmethod
    def _not_ready() -> dict:
        return {
            "ok": False,
            "vm_running": False,
            "vnc_ready": False,
            "app_ready": False,
            "vm_ready": False,
        }

    def _vnc_ready(self, deadline: float | None = None) -> bool:
        if deadline is None:
            return self.vnc_probe.listening()
        return self.vnc_probe.listening(deadline=deadline)

    def _app_ready(self, deadline: float | None = None) -> bool:
        # A socket idle timeout alone is insufficient: a trickling response
        # can keep read() alive indefinitely. Shut the socket down at the
        # absolute deadline, including while headers or a body are arriving.
        deadline = min(deadline or float("inf"), time.monotonic() + 2)
        budget = remaining(deadline, 2)
        if budget <= 0:
            return False
        target = urlsplit(self.config.ready_url)
        connection = http.client.HTTPConnection(
            target.hostname, target.port, timeout=budget
        )
        timer: threading.Timer | None = None
        try:
            connection.connect()
            active_socket = connection.sock
            if active_socket is None:
                return False

            def abort() -> None:
                try:
                    active_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = threading.Timer(remaining(deadline, 2), abort)
            timer.daemon = True
            timer.start()
            connection.request(
                "GET", target.path or "/", headers={"Accept": "application/json"}
            )
            response = connection.getresponse()
            if response.status != 200:
                return False
            lengths = response.headers.get_all("Content-Length", [])
            if len(lengths) > 1 or (response.chunked and lengths):
                return False
            if lengths:
                declared = lengths[0].strip()
                if re.fullmatch(r"[0-9]+", declared) is None:
                    return False
                length = int(declared)
                if not 1 <= length <= 512:
                    return False
                body = response.read(length)
                if len(body) != length:
                    return False
            else:
                body = response.read(513)
                if not body or len(body) > 512:
                    return False
            return time.monotonic() < deadline and json.loads(body).get("ready") is True
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            return False
        finally:
            if timer is not None:
                timer.cancel()
            connection.close()


class VncClientDrain:
    """Read Windows TCP state without consuming a VMware VNC connection."""

    def __init__(self, port: int, vmx_path: Path):
        self.port = port
        self.vmx_path = vmx_path

    def _connections(
        self, *, deadline: float | None = None
    ) -> list[tuple[str, str, int]] | None:
        budget = remaining(deadline, 5)
        if budget <= 0:
            return None
        try:
            result = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=budget,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        connections: list[tuple[str, str, int]] = []
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 2 or parts[0].upper() != "TCP":
                continue
            address, separator, port = parts[1].rpartition(":")
            if not separator or port != str(self.port):
                continue
            if len(parts) != 5 or not address or not parts[4].isdigit():
                return None
            state, pid = parts[3].upper(), int(parts[4])
            # Windows reports PID 0 for stale TIME_WAIT rows after a socket closes.
            if pid <= 0 and state != "TIME_WAIT":
                return None
            connections.append((address, state, pid))
        return connections

    def _owner_is_fixed_vmx(self, pid: int, *, deadline: float | None = None) -> bool:
        """Ask Windows to verify the PID without returning its command line."""
        budget = remaining(deadline, 5)
        if budget <= 0:
            return False
        encoded_path = base64.b64encode(str(self.vmx_path).encode("utf-16le")).decode(
            "ascii"
        )
        owner_script = Path(__file__).with_name("Test-CosmoVncOwner.ps1")
        try:
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(owner_script),
                    "-ProcessId",
                    str(pid),
                    "-VmxPathBase64",
                    encoded_path,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=budget,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0 and result.stdout.strip() == "1"

    def _owned_listener(
        self, connections: list[tuple[str, str, int]], *, deadline: float | None = None
    ) -> bool:
        listeners = [
            (address, pid)
            for address, state, pid in connections
            if state == "LISTENING"
        ]
        if len(listeners) != 1 or listeners[0][0] != "127.0.0.1":
            return False
        listener_pid = listeners[0][1]
        if any(
            pid != listener_pid for _, state, pid in connections if state != "TIME_WAIT"
        ):
            return False
        if deadline is None:
            return self._owner_is_fixed_vmx(listener_pid)
        return self._owner_is_fixed_vmx(listener_pid, deadline=deadline)

    def listening(self, *, deadline: float | None = None) -> bool:
        connections = self._connections(deadline=deadline)
        return connections is not None and self._owned_listener(
            connections, deadline=deadline
        )

    def lease_blocker(self, *, deadline: float | None = None) -> str | None:
        """Inspect one TCP snapshot for an owned listener without live clients."""
        connections = self._connections(deadline=deadline)
        if connections is None:
            return "READY_TIMEOUT"
        if any(state not in {"LISTENING", "TIME_WAIT"} for _, state, _ in connections):
            return "VNC_CLIENTS_ACTIVE"
        if not self._owned_listener(connections, deadline=deadline):
            return "READY_TIMEOUT"
        return None

    def ready_for_lease(self, *, deadline: float | None = None) -> bool:
        return self.lease_blocker(deadline=deadline) is None

    def preflight_blocker(self) -> str | None:
        """Allow a stopped VM, but distinguish clients and probe/owner failures."""
        connections = self._connections()
        if connections is None:
            return "VNC_PROBE_UNAVAILABLE"
        if any(state not in {"LISTENING", "TIME_WAIT"} for _, state, _ in connections):
            return "VNC_CLIENTS_ACTIVE"
        if any(
            state == "LISTENING" for _, state, _ in connections
        ) and not self._owned_listener(connections):
            return "VNC_OWNER_UNVERIFIED"
        return None

    def drained(self) -> bool:
        return self.preflight_blocker() is None


class Journal:
    """Small durable record so retrying an operation ID never repeats a reset."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        # Held for the entire Agent lifetime and released in close().
        self._lock_file = open(str(path) + ".lock", "a+b")  # noqa: SIM115
        try:
            self._acquire_instance_lock()
            with closing(self._connect()) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS operations (
                    operation_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    ready INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    updated_at TEXT NOT NULL
                )""")
                db.execute(
                    """UPDATE operations SET status='FAILED', ready=0,
                    error='AGENT_RESTARTED', updated_at=?
                    WHERE status IN ('PENDING','RUNNING')""",
                    (self._now(),),
                )
        except Exception:
            self._lock_file.close()
            raise

    def _acquire_instance_lock(self) -> None:
        if os.name == "nt":
            import msvcrt

            if self._lock_file.seek(0, os.SEEK_END) == 0:
                self._lock_file.write(b"0")
                self._lock_file.flush()
            self._lock_file.seek(0)
            try:
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError(
                    "another host agent owns the operation journal"
                ) from exc
        else:
            import fcntl

            try:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError(
                    "another host agent owns the operation journal"
                ) from exc

    def close(self) -> None:
        self._lock_file.close()

    def _connect(self, *, timeout: float = 5) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=timeout)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()  # noqa: UP017 - Python 3.10 support

    @staticmethod
    def _snapshot(row: sqlite3.Row) -> dict:
        result = {
            "operation_id": row["operation_id"],
            "status": row["status"],
            "ready": bool(row["ready"]),
        }
        if row["error"]:
            result["error"] = row["error"]
        return result

    def get(self, operation_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
        return self._snapshot(row) if row else None

    def create_or_get(self, operation_id: str) -> tuple[dict, bool]:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            if existing:
                return self._snapshot(existing), False
            busy = db.execute(
                "SELECT 1 FROM operations WHERE status IN ('PENDING','RUNNING') LIMIT 1"
            ).fetchone()
            if busy:
                raise AgentError(409, "RESET_BUSY", "다른 초기화 작업이 진행 중입니다.")
            db.execute(
                "INSERT INTO operations(operation_id,status,ready,updated_at) VALUES(?, 'PENDING', 0, ?)",
                (operation_id, self._now()),
            )
        return {"operation_id": operation_id, "status": "PENDING", "ready": False}, True

    def set_status(
        self,
        operation_id: str,
        status: str,
        ready: bool = False,
        error: str | None = None,
        *,
        db_timeout: float = 5,
    ) -> None:
        with self._lock, closing(self._connect(timeout=db_timeout)) as db, db:
            db.execute(
                "UPDATE operations SET status=?,ready=?,error=?,updated_at=? WHERE operation_id=?",
                (status, int(ready), error, self._now(), operation_id),
            )

    def recover_orphans(self) -> None:
        # Called only after the current agent has no worker. This is a journal
        # repair, never a second VM reset for the same operation ID.
        with self._lock, closing(self._connect(timeout=0.25)) as db, db:
            db.execute(
                """UPDATE operations SET status='FAILED', ready=0,
                error='JOURNAL_WRITE_FAILED', updated_at=?
                WHERE status IN ('PENDING','RUNNING')""",
                (self._now(),),
            )


class Agent:
    def __init__(
        self,
        config: Config,
        vmrun: Vmrun | None = None,
        readiness: Readiness | None = None,
        drain: VncClientDrain | None = None,
    ):
        self.config = config
        self.vmrun = vmrun or Vmrun(config)
        self.drain = drain or VncClientDrain(config.vnc_port, config.vmx_path)
        self.readiness = readiness or Readiness(config, self.vmrun, self.drain)
        self.journal = Journal(config.db_path)
        self._lifecycle_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._stopping = threading.Event()
        self._workers: set[threading.Thread] = set()
        self._journal_fault = threading.Event()
        self._closed = False

    def close(self) -> None:
        # Keep the journal's process lock until every worker has stopped. A new
        # agent must not mark a RUNNING operation failed while an old worker can
        # still change the same VM or overwrite its final status.
        with self._close_lock:
            with self._lifecycle_lock:
                if self._closed:
                    return
                self._stopping.set()
                workers = tuple(self._workers)
            deadline = (
                time.monotonic() + self.config.command_timeout + SHUTDOWN_GRACE_SECONDS
            )
            for worker in workers:
                worker.join(max(0, deadline - time.monotonic()))
            if any(worker.is_alive() for worker in workers):
                # The lock stays held; callers may retry close after the worker
                # exits, but another agent cannot start concurrently.
                raise RuntimeError(
                    "host agent worker did not stop before shutdown timeout"
                )
            with self._lifecycle_lock:
                self.journal.close()
                self._closed = True

    def health(self) -> dict:
        return self.readiness.observe()

    def reset(self, operation_id: str) -> tuple[dict, int]:
        if not OPERATION_ID.fullmatch(operation_id):
            raise AgentError(
                400, "INVALID_OPERATION_ID", "operation_id 형식이 올바르지 않습니다."
            )
        with self._lifecycle_lock:
            if self._stopping.is_set():
                raise AgentError(
                    503, "AGENT_STOPPING", "호스트 에이전트가 종료 중입니다."
                )
            self._recover_journal()
            try:
                result, created = self.journal.create_or_get(operation_id)
            except sqlite3.Error as exc:
                raise AgentError(
                    503, "JOURNAL_UNAVAILABLE", "작업 기록을 읽을 수 없습니다."
                ) from exc
            if created:
                worker = threading.Thread(
                    target=self._reset_worker, args=(operation_id,), daemon=True
                )
                self._workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    self._workers.discard(worker)
                    self._persist_terminal(
                        operation_id, "FAILED", error="WORKER_UNAVAILABLE"
                    )
                    raise AgentError(
                        500, "WORKER_UNAVAILABLE", "초기화 작업을 시작할 수 없습니다."
                    )
        return result, 202 if created else 200

    def _ensure_active(self) -> None:
        if self._stopping.is_set():
            raise StepError("AGENT_STOPPED")

    def _recover_journal(self) -> None:
        if not self._journal_fault.is_set():
            return
        if self._workers:
            raise AgentError(503, "JOURNAL_UNAVAILABLE", "작업 기록을 복구 중입니다.")
        try:
            self.journal.recover_orphans()
        except sqlite3.Error as exc:
            raise AgentError(
                503, "JOURNAL_UNAVAILABLE", "작업 기록을 복구할 수 없습니다."
            ) from exc
        self._journal_fault.clear()

    def _persist_terminal(
        self,
        operation_id: str,
        status: str,
        *,
        ready: bool = False,
        error: str | None = None,
    ) -> None:
        # Retry only the final journal write. VM commands must never be replayed
        # because a database lock prevented recording their result.
        for attempt in range(TERMINAL_WRITE_ATTEMPTS):
            try:
                self.journal.set_status(
                    operation_id, status, ready=ready, error=error, db_timeout=0.25
                )
                return
            except sqlite3.Error:
                if attempt + 1 < TERMINAL_WRITE_ATTEMPTS:
                    time.sleep(0.05)
        self._journal_fault.set()

    def _reset_worker(self, operation_id: str) -> None:
        terminal_status = "FAILED"
        terminal_error: str | None = "RESET_FAILED"
        terminal_ready = False
        try:
            self.journal.set_status(operation_id, "RUNNING")
            self._ensure_active()
            preflight_error = self.drain.preflight_blocker()
            if preflight_error is not None:
                raise StepError(preflight_error)
            self._ensure_active()
            running = self.vmrun.is_running()
            self._ensure_active()
            if running:
                self.vmrun.stop()
                self._ensure_active()
            self.vmrun.revert()
            self._ensure_active()
            # Reverting a powered-on memory snapshot may already resume the VM.
            # Starting it again would fail and wrongly block the next lease.
            running = self.vmrun.is_running()
            self._ensure_active()
            if not running:
                self.vmrun.start()
                self._ensure_active()
            deadline = time.monotonic() + self.config.ready_timeout
            last_error = "READY_TIMEOUT"
            while time.monotonic() < deadline:
                self._ensure_active()
                observation = self.readiness.observe(deadline=deadline)
                if observation.get("error"):
                    last_error = observation["error"]
                elif observation.get("ok"):
                    last_error = "READY_TIMEOUT"
                if time.monotonic() >= deadline:
                    break
                if observation["vm_ready"]:
                    self._ensure_active()
                    lease_error = self.drain.lease_blocker(deadline=deadline)
                    if lease_error is None:
                        self._ensure_active()
                        if time.monotonic() < deadline:
                            terminal_status = "SUCCEEDED"
                            terminal_error = None
                            terminal_ready = True
                            return
                    last_error = lease_error or "READY_TIMEOUT"
                self._stopping.wait(remaining(deadline, self.config.poll_interval))
            self._ensure_active()
            raise StepError(last_error)
        except StepError as exc:
            terminal_error = exc.code
        except sqlite3.Error:
            terminal_error = "JOURNAL_UNAVAILABLE"
        except Exception:  # noqa: BLE001 - fail closed without exposing vmrun details
            terminal_error = "RESET_FAILED"
        finally:
            if terminal_ready and time.monotonic() >= deadline:
                terminal_status = "FAILED"
                terminal_error = "READY_TIMEOUT"
                terminal_ready = False
            try:
                self._persist_terminal(
                    operation_id,
                    terminal_status,
                    ready=terminal_ready,
                    error=terminal_error,
                )
            finally:
                with self._lifecycle_lock:
                    self._workers.discard(threading.current_thread())

    def operation(self, operation_id: str) -> dict:
        with self._lifecycle_lock:
            self._recover_journal()
            try:
                result = self.journal.get(operation_id)
            except sqlite3.Error as exc:
                raise AgentError(
                    503, "JOURNAL_UNAVAILABLE", "작업 기록을 읽을 수 없습니다."
                ) from exc
        if result is None:
            raise AgentError(404, "OPERATION_NOT_FOUND", "작업을 찾을 수 없습니다.")
        return result


def make_server(address: tuple[str, int], agent: Agent) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ONECLICK-Host-Agent/0.1"
        protocol_version = "HTTP/1.0"

        def setup(self) -> None:
            # Bound both header and body reads; a slow client must not retain
            # one server thread indefinitely.
            self.request.settimeout(REQUEST_TIMEOUT_SECONDS)
            super().setup()

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def log_message(self, _format: str, *_args: object) -> None:
            # Never write credentials or request content to the host console.
            pass

        def _dispatch(self, method: str) -> None:
            try:
                self._authorize()
                path = urlsplit(self.path).path
                if method == "GET" and path == "/internal/health":
                    self._json(200, agent.health())
                    return
                if method == "POST" and path == "/internal/vm/reset":
                    body = self._body()
                    if set(body) != {"operation_id"} or not isinstance(
                        body["operation_id"], str
                    ):
                        raise AgentError(
                            400, "INVALID_REQUEST", "operation_id 문자열만 필요합니다."
                        )
                    result, status = agent.reset(body["operation_id"])
                    self._json(status, result)
                    return
                if method == "GET" and path.startswith("/internal/operations/"):
                    operation_id = path.removeprefix("/internal/operations/")
                    if not OPERATION_ID.fullmatch(operation_id):
                        raise AgentError(
                            400,
                            "INVALID_OPERATION_ID",
                            "operation_id 형식이 올바르지 않습니다.",
                        )
                    self._json(200, agent.operation(operation_id))
                    return
                raise AgentError(404, "NOT_FOUND", "요청한 경로를 찾을 수 없습니다.")
            except AgentError as exc:
                self._json(
                    exc.status, {"error": {"code": exc.code, "message": exc.message}}
                )
            except TimeoutError:
                self.close_connection = True
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001 - never expose server internals to callers
                self._json(
                    500,
                    {
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "내부 오류가 발생했습니다.",
                        }
                    },
                )

        def _authorize(self) -> None:
            values = self.headers.get_all("Authorization") or []
            if len(values) != 1:
                raise AgentError(401, "UNAUTHORIZED", "인증이 필요합니다.")
            value = values[0]
            prefix = "Bearer "
            supplied = value[len(prefix) :] if value.startswith(prefix) else ""
            if not hmac.compare_digest(supplied, agent.config.token):
                raise AgentError(401, "UNAUTHORIZED", "인증이 필요합니다.")

        def _body(self) -> dict:
            lengths = self.headers.get_all("Content-Length") or []
            if len(lengths) != 1:
                raise AgentError(
                    400, "INVALID_REQUEST", "요청 길이가 올바르지 않습니다."
                )
            try:
                length = int(lengths[0])
            except ValueError as exc:
                raise AgentError(
                    400, "INVALID_REQUEST", "요청 길이가 올바르지 않습니다."
                ) from exc
            if length < 1:
                raise AgentError(
                    400, "INVALID_REQUEST", "요청 본문 크기가 올바르지 않습니다."
                )
            if length > 2048:
                raise AgentError(
                    413, "INVALID_REQUEST", "요청 본문 크기가 올바르지 않습니다."
                )
            try:
                body = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeDecodeError) as exc:
                raise AgentError(
                    400, "INVALID_REQUEST", "JSON 형식이 올바르지 않습니다."
                ) from exc
            if not isinstance(body, dict):
                raise AgentError(400, "INVALID_REQUEST", "JSON 객체가 필요합니다.")
            return body

        def _json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    config = Config.from_env()
    vmrun = Vmrun(config)
    try:
        if not vmrun.has_fixed_snapshot():
            raise StepError("VM_SNAPSHOT_MISSING")
    except Exception:  # noqa: BLE001 - vmrun exception context may contain the VM password
        # vmrun failures, including a timeout, may carry argv with the VM
        # encryption password in their exception context. Never print them.
        raise SystemExit(
            "HOST_AGENT_PREFLIGHT_FAILED: Check the fixed VM password and clean snapshot."
        ) from None
    agent = Agent(config, vmrun=vmrun)
    server = make_server((config.bind, config.port), agent)
    print(f"ONECLICK host agent listening on {config.bind}:{config.port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        agent.close()


if __name__ == "__main__":
    main()
